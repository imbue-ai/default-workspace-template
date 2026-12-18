import socket

import pytest

from auth_sandbox.callback import (
    MAX_CALLBACK_PARAMETERS_LENGTH,
    carries_state,
    deliver_to_loopback,
    loopback_port_of_state,
    parse_callback_parameters,
    state_of_authorization_url,
)
from auth_sandbox.errors import RequestBodyError
from auth_sandbox.testing import latchkey_loopback

_STATE = "119332fb-b6fc-4207-93f4-39335c8b82bd.YUhSMGNITTZMeTlsZUE.46273"
_AUTHORIZATION_URL = (
    "https://accounts.example.com/o/oauth2/v2/auth?client_id=cid&redirect_uri="
    f"https%3A%2F%2Fimbue-ai.github.io%2Foauth-callback%2F&state={_STATE}&scope=a%20b"
)


def test_parse_callback_parameters_reads_the_query_as_the_names_and_values_it_holds() -> (
    None
):
    assert parse_callback_parameters(
        {"parameters": f"code=4%2F0Ab_c&state={_STATE}&scope=a+b&empty=", "later": 1}
    ) == (
        ("code", "4/0Ab_c"),
        ("state", _STATE),
        ("scope", "a b"),
        ("empty", ""),
    )


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"parameters": None},
        {"parameters": ["code=1"]},
        {"parameters": ""},
        {"parameters": "c" * (MAX_CALLBACK_PARAMETERS_LENGTH + 1)},
        # A lone surrogate, which JSON can carry and UTF-8 cannot.
        {"parameters": "code=c&state=\ud800"},
    ],
)
def test_parse_callback_parameters_refuses_a_body_that_names_no_query_string(
    document: dict[str, object],
) -> None:
    with pytest.raises(RequestBodyError, match="'parameters' must be a query string"):
        parse_callback_parameters(document)


def test_the_state_of_an_authorization_address_is_the_one_latchkey_put_there() -> None:
    assert state_of_authorization_url(_AUTHORIZATION_URL) == _STATE
    assert state_of_authorization_url("https://accounts.example.com/auth?x=1") is None
    assert state_of_authorization_url("not an address") is None


def test_a_callback_answers_an_authorization_request_only_with_its_state() -> None:
    assert carries_state((("code", "c"), ("state", _STATE)), _STATE) is True
    assert carries_state((("code", "c"), ("state", _STATE + "0")), _STATE) is False
    assert carries_state((("code", "c"),), _STATE) is False
    assert carries_state((("state", ""),), _STATE) is False


@pytest.mark.parametrize(
    ("state", "port"),
    [
        (_STATE, 46273),
        ("random.1024", 1024),
        ("random.payload.65535", 65535),
        ("random.payload.", None),
        ("random.payload.4627x", None),
        ("random.payload.-80", None),
        ("random.payload.0", None),
        ("random.payload.65536", None),
        # Digits of another script are not a port.
        ("random.payload.٤٦", None),
        ("", None),
    ],
)
def test_the_loopback_port_is_the_last_part_of_the_state_and_only_digits(
    state: str, port: int | None
) -> None:
    assert loopback_port_of_state(state) == port


def test_a_callback_is_repeated_to_the_loopback_server_which_counts_as_answered_whatever_it_answers() -> (
    None
):
    received: list[list[tuple[str, str]]] = []
    parameters = (("code", "4/0Ab_c d"), ("state", _STATE), ("scope", "a b"))
    with latchkey_loopback(received, status=400) as port:
        assert deliver_to_loopback(port, parameters, 5.0) is True

    assert received == [list(parameters)]
    # Nothing listens there any more: the login has ended.
    assert deliver_to_loopback(port, parameters, 5.0) is False


def test_a_loopback_server_that_does_not_answer_in_time_has_not_answered() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        # Connections are taken by the system and never read.
        listener.listen(1)
        port = listener.getsockname()[1]

        assert deliver_to_loopback(port, (("state", _STATE),), 0.2) is False
