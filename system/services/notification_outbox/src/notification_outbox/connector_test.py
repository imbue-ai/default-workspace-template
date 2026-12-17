import json

import httpx
import pytest

from notification_outbox.connector import ConnectorAnswer
from notification_outbox.connector import ConnectorReply
from notification_outbox.connector import HttpConnectorClient
from notification_outbox.testing import make_share_materials

_ADD_BODY = {"notification_id": "msg-4f1c", "kind": "agent_message", "chat_id": ""}
_MATERIALS = make_share_materials(relay_token="relay-token-60457", connector_url="https://connector.test")


def test_a_200_is_accepted_and_the_request_carries_the_relay_token_to_the_connector_path() -> None:
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"is_new": True, "is_viewed": False})

    client = HttpConnectorClient(transport=httpx.MockTransport(answer))
    materials = make_share_materials(relay_token="relay-token-81723", connector_url="https://connector.test/base")

    reply = client.post(materials, "/workspace-notifications", _ADD_BODY)

    assert reply == ConnectorReply(answer=ConnectorAnswer.ACCEPTED, status=200)
    assert len(requests) == 1
    assert requests[0].method == "POST"
    assert str(requests[0].url) == "https://connector.test/base/workspace-notifications"
    assert requests[0].headers["Authorization"] == "Bearer relay-token-81723"
    assert json.loads(requests[0].content) == _ADD_BODY


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, ConnectorAnswer.REFUSED),
        (413, ConnectorAnswer.REFUSED),
        (422, ConnectorAnswer.REFUSED),
        (401, ConnectorAnswer.RETRY),
        (404, ConnectorAnswer.RETRY),
        (500, ConnectorAnswer.RETRY),
        (503, ConnectorAnswer.RETRY),
        (429, ConnectorAnswer.RATE_LIMITED),
    ],
)
def test_each_status_the_readme_names_maps_to_what_the_sender_must_do(status: int, expected: ConnectorAnswer) -> None:
    client = HttpConnectorClient(transport=httpx.MockTransport(lambda _request: httpx.Response(status, json={})))

    assert client.post(_MATERIALS, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=expected, status=status
    )


def _raising(error: Exception) -> httpx.MockTransport:
    def answer(_request: httpx.Request) -> httpx.Response:
        raise error

    return httpx.MockTransport(answer)


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("Connection refused"), httpx.ReadTimeout("timed out"), httpx.ConnectTimeout("timed out")],
)
def test_a_refused_connection_or_a_timeout_is_unreachable(error: Exception) -> None:
    client = HttpConnectorClient(transport=_raising(error))

    assert client.post(_MATERIALS, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=ConnectorAnswer.UNREACHABLE, status=None
    )


def test_a_connection_dropped_mid_answer_is_retried_for_the_entry_alone() -> None:
    client = HttpConnectorClient(transport=_raising(httpx.RemoteProtocolError("peer closed the connection")))

    assert client.post(_MATERIALS, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=ConnectorAnswer.RETRY, status=None
    )


def test_a_connector_url_that_is_no_url_is_retried_since_a_new_share_may_correct_it() -> None:
    client = HttpConnectorClient(transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})))
    materials = make_share_materials(relay_token="relay-token-60457", connector_url="https://connector.test:no-port")

    assert client.post(materials, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=ConnectorAnswer.RETRY, status=None
    )


def test_an_answer_whose_body_cannot_be_decoded_is_retried_rather_than_raised() -> None:
    corrupt = httpx.MockTransport(
        lambda _request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"no gzip here 4417")
    )
    client = HttpConnectorClient(transport=corrupt)

    assert client.post(_MATERIALS, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=ConnectorAnswer.RETRY, status=None
    )


def test_too_many_redirects_is_retried_rather_than_raised() -> None:
    error = httpx.TooManyRedirects("redirected 21 times")
    client = HttpConnectorClient(transport=_raising(error))

    assert client.post(_MATERIALS, "/workspace-notifications", _ADD_BODY) == ConnectorReply(
        answer=ConnectorAnswer.RETRY, status=None
    )
