import json
from collections.abc import Callable
from collections.abc import Mapping
from datetime import timedelta

import httpx
import pytest

from imbue.app_sdk.errors import AppNotRegisteredError
from imbue.app_sdk.errors import ShellUnreachableError
from notification_outbox.inbox_client import HttpInboxClient
from notification_outbox.inbox_client import InboxAnswer
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.inbox_client import InboxReply
from notification_outbox.testing import FakeClock
from notification_outbox.testing import StandInResolver
from notification_outbox.testing import loopback_inbox

_ADD_BODY = {"notification_id": "msg-4f1c", "chat_id": "", "message": "The report is ready."}


def _client(
    answer: Callable[[httpx.Request], httpx.Response], resolver: StandInResolver, fake_clock: FakeClock
) -> HttpInboxClient:
    return HttpInboxClient(
        resolve_url=resolver.resolve,
        transport=httpx.MockTransport(answer),
        monotonic=fake_clock.monotonic,
        started_at=fake_clock.monotonic(),
    )


def test_a_200_is_accepted_and_the_body_is_posted_to_the_apps_v1_route_with_no_identity_header(
    fake_clock: FakeClock,
) -> None:
    # Breaks: the add goes to another path, carries an identity header the app refuses from a sender, or is changed.
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"is_new": True, "is_viewed": False})

    client = _client(answer, StandInResolver(url="http://127.0.0.1:8471"), fake_clock)

    reply = client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.ACCEPTED, status=200)
    assert len(requests) == 1
    assert requests[0].method == "POST"
    assert str(requests[0].url) == "http://127.0.0.1:8471/api/notifications/v1/entries"
    assert "X-Imbue-Identity" not in requests[0].headers
    assert json.loads(requests[0].content) == _ADD_BODY


def _answering(status: int, answer: Mapping[str, object]) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(status, json=answer)


@pytest.mark.parametrize(("status", "code"), [(400, "INVALID_REQUEST"), (413, "TOO_LARGE"), (422, "OVER_LIMIT")])
def test_a_malformed_too_large_or_over_limit_answer_is_refused_for_good(
    fake_clock: FakeClock, status: int, code: str
) -> None:
    # Breaks: an entry the app can never take is retried every 15 minutes until it is 72 hours old.
    client = _client(_answering(status, {"detail": "refused", "code": code}), StandInResolver(), fake_clock)

    assert client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.REFUSED, status=status
    )


def test_a_429_to_an_add_is_the_workspaces_cap_reached(fake_clock: FakeClock) -> None:
    # Breaks: the outbox keeps adding after the daily cap, rather than holding every add for 15 minutes.
    answer = {"detail": "the daily cap is reached", "code": "CAP_REACHED", "limit": 500}
    client = _client(_answering(429, answer), StandInResolver(), fake_clock)

    assert client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.CAP_REACHED, status=429
    )


def test_a_429_to_a_chat_read_is_retried_for_the_entry_alone(fake_clock: FakeClock) -> None:
    # Breaks: a chat read, which the cap never limits, holds every add for 15 minutes.
    client = _client(_answering(429, {"detail": "slow down", "code": "CAP_REACHED"}), StandInResolver(), fake_clock)
    body = {"chat_id": "chat-7", "looked_at": "2026-12-16T12:00:00+00:00"}

    assert client.post(InboxOperation.CHAT_READS, body, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.RETRY, status=429
    )


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"detail": "no such version", "code": "NOT_FOUND"}, id="NOT_FOUND"),
        pytest.param({"detail": "Not Found"}, id="no code"),
        pytest.param({"detail": "gone", "code": "SOMETHING_ELSE"}, id="another code"),
    ],
)
def test_a_404_with_any_code_or_none_is_no_inbox(fake_clock: FakeClock, answer: dict[str, object]) -> None:
    # Breaks: an app that does not serve v1 has every send retried for 72 hours instead of desktop-only delivery.
    client = _client(_answering(404, answer), StandInResolver(), fake_clock)

    assert client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.NO_INBOX, status=404
    )


def test_a_403_in_workspace_only_is_no_inbox_and_warned_about(
    fake_clock: FakeClock, loguru_records: list[str]
) -> None:
    # Breaks: a call that went through a proxy, which the app refuses, either retries for 72 hours or falls silently
    # to desktop-only delivery.
    answer = {"detail": "a sender route is for callers inside the workspace", "code": "IN_WORKSPACE_ONLY"}
    client = _client(_answering(403, answer), StandInResolver(), fake_clock)

    reply = client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.NO_INBOX, status=403)
    warnings = [record for record in loguru_records if record.startswith("WARNING ")]
    assert len(warnings) == 1
    assert "IN_WORKSPACE_ONLY" in warnings[0]


def _recording(requests: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"is_new": True, "is_viewed": False})

    return answer


def test_no_app_named_inbox_after_the_boot_grace_is_no_inbox_and_nothing_is_posted(fake_clock: FakeClock) -> None:
    # Breaks: a workspace without the inbox app has every send retried for 72 hours instead of desktop-only delivery.
    requests: list[httpx.Request] = []
    client = _client(_recording(requests), StandInResolver(error=AppNotRegisteredError("no inbox")), fake_clock)
    fake_clock.advance(timedelta(minutes=5, seconds=1))

    reply = client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.NO_INBOX, status=None)
    assert requests == []


@pytest.mark.parametrize("since_start", [timedelta(0), timedelta(minutes=4, seconds=59)])
def test_no_app_named_inbox_within_5_minutes_of_the_start_is_unreachable_and_nothing_is_posted(
    fake_clock: FakeClock, since_start: timedelta
) -> None:
    # Breaks: a send made while the workspace boots, before the inbox app has registered, is delivered desktop-only.
    requests: list[httpx.Request] = []
    client = _client(_recording(requests), StandInResolver(error=AppNotRegisteredError("no inbox")), fake_clock)
    fake_clock.advance(since_start)

    reply = client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.UNREACHABLE, status=None)
    assert requests == []


def _raising(error: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def answer(_request: httpx.Request) -> httpx.Response:
        raise error

    return answer


@pytest.mark.parametrize(
    ("answer", "resolver_error", "status"),
    [
        pytest.param(_answering(200, {}), ShellUnreachableError("the shell did not answer"), None, id="no shell"),
        pytest.param(_raising(httpx.ConnectError("Connection refused")), None, None, id="refused"),
        pytest.param(_raising(httpx.ReadError("Connection reset by peer")), None, None, id="reset"),
        pytest.param(_raising(httpx.ReadTimeout("timed out")), None, None, id="read timeout"),
        pytest.param(_raising(httpx.ConnectTimeout("timed out")), None, None, id="connect timeout"),
        pytest.param(
            _raising(httpx.RemoteProtocolError("Server disconnected without sending a response")),
            None,
            None,
            id="dropped mid-answer",
        ),
        pytest.param(_answering(500, {"detail": "disk full", "code": "STORAGE_FAILED"}), None, 500, id="500"),
        pytest.param(_answering(503, {"detail": "starting"}), None, 503, id="503"),
    ],
)
def test_a_shell_or_app_that_is_down_or_failing_is_unreachable(
    fake_clock: FakeClock,
    answer: Callable[[httpx.Request], httpx.Response],
    resolver_error: Exception | None,
    status: int | None,
) -> None:
    # Breaks: a down or failing app has each entry retried on its own schedule, one request per entry per pass, or is
    # taken as no inbox and the send delivered desktop-only.
    client = _client(answer, StandInResolver(error=resolver_error), fake_clock)

    assert client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.UNREACHABLE, status=status
    )


@pytest.mark.parametrize(
    ("answer", "url", "status"),
    [
        pytest.param(_answering(302, {}), "http://127.0.0.1:8471", 302, id="302"),
        pytest.param(_answering(401, {"detail": "no"}), "http://127.0.0.1:8471", 401, id="401"),
        pytest.param(_answering(403, {"detail": "forbidden"}), "http://127.0.0.1:8471", 403, id="403 with no code"),
        pytest.param(
            _raising(httpx.LocalProtocolError("Illegal header value")),
            "http://127.0.0.1:8471",
            None,
            id="a request the client could not send",
        ),
        pytest.param(
            _raising(httpx.UnsupportedProtocol("Request URL has an unsupported protocol 'ftp://'")),
            "ftp://127.0.0.1:8471",
            None,
            id="an inventory URL of another scheme",
        ),
        pytest.param(
            lambda _request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"no gzip 4417"),
            "http://127.0.0.1:8471",
            None,
            id="an answer that cannot be decoded",
        ),
        pytest.param(_answering(200, {}), "http://127.0.0.1:no-port", None, id="an inventory URL that is no URL"),
    ],
)
def test_an_answer_or_failure_the_contract_does_not_name_is_retried_for_the_entry_alone_and_not_raised(
    fake_clock: FakeClock, answer: Callable[[httpx.Request], httpx.Response], url: str, status: int | None
) -> None:
    # Breaks: an unexpected answer crashes the request, or holds the whole outbox as though the app were down.
    client = _client(answer, StandInResolver(url=url), fake_clock)

    assert client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0) == InboxReply(
        answer=InboxAnswer.RETRY, status=status
    )


def test_the_app_is_found_again_for_every_post_so_a_moved_app_is_followed(fake_clock: FakeClock) -> None:
    # Breaks: the client keeps the first URL it found, and posts to an app the user's change has moved.
    requests: list[httpx.Request] = []
    resolver = StandInResolver(url="http://127.0.0.1:8471")
    client = _client(_recording(requests), resolver, fake_clock)

    client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)
    resolver.url = "http://127.0.0.1:9312"
    client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert resolver.call_count == 2
    assert [str(request.url) for request in requests] == [
        "http://127.0.0.1:8471/api/notifications/v1/entries",
        "http://127.0.0.1:9312/api/notifications/v1/entries",
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({**_ADD_BODY, "message": "Saved \ud800"}, id="a lone surrogate"),
        pytest.param({**_ADD_BODY, "title": float("nan")}, id="NaN"),
        pytest.param({**_ADD_BODY, "destination": {"page": [float("inf")]}}, id="Infinity"),
    ],
)
def test_a_body_json_cannot_encode_is_refused_without_a_request(
    fake_clock: FakeClock, body: Mapping[str, object]
) -> None:
    # Breaks: the post raises, against the client's promise never to, and the pass that made it fails.
    requests: list[httpx.Request] = []
    client = _client(_recording(requests), StandInResolver(), fake_clock)

    reply = client.post(InboxOperation.ENTRIES, body, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.REFUSED, status=None)
    assert requests == []


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "http_proxy", "ALL_PROXY"])
def test_a_proxy_in_the_environment_is_not_used_for_the_app_on_loopback(
    fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    # Breaks: the post goes through the proxy, which the app refuses with 403 IN_WORKSPACE_ONLY, so every send falls
    # to desktop-only delivery. The network is real here: httpx ignores the environment's proxies for a stand-in.
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    # Port 9 (discard) has no listener on loopback, so a post sent through this proxy is refused.
    monkeypatch.setenv(variable, "http://127.0.0.1:9")
    with loopback_inbox() as inbox:
        client = HttpInboxClient(
            resolve_url=StandInResolver(url=inbox.url).resolve,
            monotonic=fake_clock.monotonic,
            started_at=fake_clock.monotonic(),
        )

        reply = client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=6.0)

    assert reply == InboxReply(answer=InboxAnswer.ACCEPTED, status=200)
    assert inbox.paths == ["/api/notifications/v1/entries"]


@pytest.mark.parametrize(
    ("resolve_seconds", "deadline_seconds", "post_timeout_seconds"),
    [
        # 6 s at ingest, 4 s of them spent finding the app: 2 s are left for the post.
        pytest.param(4.0, 6.0, 2.0, id="what is left of the deadline"),
        # 5.5 s spent leaves 0.5 s, below the 1 s floor a post is always given.
        pytest.param(5.5, 6.0, 1.0, id="the floor"),
        # A drain's attempt gives the resolve its own 5 s and the post its 5 s.
        pytest.param(0.0, 10.0, 5.0, id="at most 5 s"),
    ],
)
def test_the_post_has_what_is_left_of_the_deadline_after_finding_the_app(
    fake_clock: FakeClock, resolve_seconds: float, deadline_seconds: float, post_timeout_seconds: float
) -> None:
    # Breaks: a slow shell and a slow app together outlast the 8 s the library waits, so a copy the app took is
    # reported as only queued.
    timeouts: list[object] = []

    def answer(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200, json={"is_new": True, "is_viewed": False})

    resolver = StandInResolver(clock=fake_clock, seconds_per_call=resolve_seconds)
    client = _client(answer, resolver, fake_clock)

    client.post(InboxOperation.ENTRIES, _ADD_BODY, deadline_seconds=deadline_seconds)

    seconds = post_timeout_seconds
    assert timeouts == [{"connect": seconds, "read": seconds, "write": seconds, "pool": seconds}]
