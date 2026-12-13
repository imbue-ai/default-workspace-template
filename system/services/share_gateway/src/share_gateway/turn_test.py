import threading
from datetime import datetime
from datetime import timedelta
from datetime import timezone

from share_gateway.testing import FakeConnector
from share_gateway.testing import TURN_MINT_PATH
from share_gateway.testing import TURN_RATE_LIMITED_ANSWER
from share_gateway.testing import serve_connector
from share_gateway.testing import turn_minted_answer
from share_gateway.turn import MINT_TIMEOUT_SECONDS
from share_gateway.turn import REFUSAL_RETRY_INTERVAL
from share_gateway.turn import TurnCredential
from share_gateway.turn import TurnCredentialCache
from share_gateway.turn import fetch_turn_credential
from share_gateway.turn import parse_ice_servers_answer

_T0 = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
_SERVERS: list[object] = [
    {"urls": ["stun:stun.cloudflare.com:3478"]},
    {"urls": ["turn:turn.cloudflare.com:3478?transport=udp"], "username": "u", "credential": "c"},
]
_UNAVAILABLE: tuple[int, object] = (503, {"detail": {"code": "turn_unavailable", "message": "no key"}})


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def test_fetch_carries_the_relay_token_and_reads_the_credential() -> None:
    connector = FakeConnector({TURN_MINT_PATH: [turn_minted_answer(_SERVERS, "2026-10-17T13:00:00Z")]})
    with serve_connector(connector) as url:
        credential = fetch_turn_credential(url, "tok-relay", _T0)
    assert credential == TurnCredential(ice_servers=_SERVERS, fetched_at=_T0, expires_at=_T0 + timedelta(hours=1))
    assert connector.requests == [(TURN_MINT_PATH, "Bearer tok-relay")]


def test_a_structured_refusal_and_an_unreachable_connector_answer_no_credential() -> None:
    connector = FakeConnector(
        {TURN_MINT_PATH: [(403, {"detail": {"code": "turn_quota_exceeded", "message": "over quota"}})]}
    )
    with serve_connector(connector) as url:
        assert fetch_turn_credential(url, "tok", _T0) is None
    assert fetch_turn_credential("http://127.0.0.1:9", "tok", _T0) is None


def test_parse_defaults_an_unreadable_expiry_to_the_one_hour_ttl() -> None:
    parsed = parse_ice_servers_answer({"ice_servers": _SERVERS, "expires_at": "soon"}, _T0)
    assert parsed is not None
    assert parsed.expires_at == _T0 + timedelta(hours=1)
    assert parsed.reuse_until == _T0 + timedelta(minutes=30)
    assert parse_ice_servers_answer({"ice_servers": "nope"}, _T0) is None
    assert parse_ice_servers_answer([], _T0) is None


def test_the_connector_is_asked_only_by_a_relay_request_and_the_credential_is_reused_until_half_life() -> None:
    connector = FakeConnector(
        {
            TURN_MINT_PATH: [
                turn_minted_answer(_SERVERS, "2026-10-17T13:00:00Z"),
                turn_minted_answer(_SERVERS[:1], "2026-10-17T13:30:00Z"),
            ]
        }
    )
    clock = _Clock(_T0)
    with serve_connector(connector) as url:
        cache = TurnCredentialCache(url, "tok", now=clock)
        assert connector.requests == []

        assert cache.ice_servers_for_relay() == _SERVERS
        assert len(connector.requests) == 1
        clock.now = _T0 + timedelta(minutes=29)
        assert cache.ice_servers_for_relay() == _SERVERS
        assert len(connector.requests) == 1

        # Past half life the next relay request mints again, so a viewer is never handed a credential about to end.
        clock.now = _T0 + timedelta(minutes=30)
        assert cache.ice_servers_for_relay() == _SERVERS[:1]
        assert len(connector.requests) == 2


def test_a_refusal_leaves_an_empty_list_and_is_not_asked_about_again_until_the_wait_is_over() -> None:
    connector = FakeConnector(
        {TURN_MINT_PATH: [TURN_RATE_LIMITED_ANSWER, turn_minted_answer(_SERVERS, "2026-10-17T14:00:00Z")]}
    )
    clock = _Clock(_T0)
    with serve_connector(connector) as url:
        cache = TurnCredentialCache(url, "tok", now=clock)
        assert cache.ice_servers_for_relay() == []
        # Every viewer that asks during the wait is answered without the connector.
        clock.now = _T0 + timedelta(seconds=1)
        assert cache.ice_servers_for_relay() == []
        clock.now = _T0 + REFUSAL_RETRY_INTERVAL - timedelta(seconds=1)
        assert cache.ice_servers_for_relay() == []
        assert len(connector.requests) == 1

        clock.now = _T0 + REFUSAL_RETRY_INTERVAL
        assert cache.ice_servers_for_relay() == _SERVERS
        assert len(connector.requests) == 2


def test_a_credential_that_arrives_already_expired_is_waited_out_like_a_refusal() -> None:
    connector = FakeConnector({TURN_MINT_PATH: [turn_minted_answer(_SERVERS, "2026-10-17T13:00:00Z")]})
    # A workspace whose clock runs two hours ahead of the connector's.
    clock = _Clock(_T0 + timedelta(hours=2))
    with serve_connector(connector) as url:
        cache = TurnCredentialCache(url, "tok", now=clock)
        assert cache.ice_servers_for_relay() == []
        assert cache.credential is None
        clock.now += REFUSAL_RETRY_INTERVAL - timedelta(seconds=1)
        assert cache.ice_servers_for_relay() == []
        assert len(connector.requests) == 1

        clock.now += timedelta(seconds=1)
        assert cache.ice_servers_for_relay() == []
        assert len(connector.requests) == 2


def test_a_refused_mint_keeps_the_held_credential_until_it_expires() -> None:
    connector = FakeConnector({TURN_MINT_PATH: [turn_minted_answer(_SERVERS, "2026-10-17T13:00:00Z"), _UNAVAILABLE]})
    clock = _Clock(_T0)
    with serve_connector(connector) as url:
        cache = TurnCredentialCache(url, "tok", now=clock)
        cache.ice_servers_for_relay()
        clock.now = _T0 + timedelta(minutes=31)
        assert cache.ice_servers_for_relay() == _SERVERS
        assert len(connector.requests) == 2
        # The refusal is believed for the retry interval even though the credential is past its half life.
        clock.now = _T0 + timedelta(minutes=31) + REFUSAL_RETRY_INTERVAL - timedelta(seconds=1)
        assert cache.ice_servers_for_relay() == _SERVERS
        assert len(connector.requests) == 2

        clock.now = _T0 + timedelta(hours=1)
        assert cache.ice_servers_for_relay() == []
        assert cache.credential is None
        assert len(connector.requests) == 3


def test_relay_requests_that_arrive_during_a_mint_share_its_one_connector_call() -> None:
    connector = FakeConnector(
        {TURN_MINT_PATH: [turn_minted_answer(_SERVERS, "2026-10-17T13:00:00Z")]}, held_path=TURN_MINT_PATH
    )
    request_count = 8
    all_asking = threading.Barrier(request_count)
    answers: list[list[object]] = []

    with serve_connector(connector) as url:
        cache = TurnCredentialCache(url, "tok", now=_Clock(_T0))

        def ask() -> None:
            all_asking.wait(timeout=MINT_TIMEOUT_SECONDS)
            answers.append(cache.ice_servers_for_relay())

        threads = [threading.Thread(target=ask) for _ in range(request_count)]
        for thread in threads:
            thread.start()
        assert connector.is_held_request_received.wait(timeout=MINT_TIMEOUT_SECONDS)
        connector.release.set()
        for thread in threads:
            thread.join(timeout=MINT_TIMEOUT_SECONDS)

    assert answers == [_SERVERS] * request_count
    assert connector.requests == [(TURN_MINT_PATH, "Bearer tok")]


def test_a_cache_is_for_one_connector_and_one_relay_token() -> None:
    cache = TurnCredentialCache("https://connector.example.com", "tok")
    assert cache.is_for("https://connector.example.com", "tok") is True
    assert cache.is_for("https://connector.example.com", "tok-of-the-next-share") is False
    assert cache.is_for("https://connector.other.example.com", "tok") is False
