import json
from pathlib import Path

import pytest

from share_gateway.assignment import DEFAULT_POLL_SECONDS
from share_gateway.assignment import PublishedEndpoint
from share_gateway.assignment import RelayAssignment
from share_gateway.assignment import RelayTokenUnrecognizedError
from share_gateway.assignment import changed_relay_ids
from share_gateway.assignment import load_assignment
from share_gateway.assignment import parse_assignment
from share_gateway.assignment import read_cached_assignment
from share_gateway.assignment import write_cached_assignment
from share_gateway.testing import ASSIGNMENT_PATH
from share_gateway.testing import FakeConnector
from share_gateway.testing import RELAY_TOKEN_UNRECOGNIZED_ANSWER
from share_gateway.testing import serve_connector
from share_gateway.testing import serve_json

_RELAY_A = "relay-" + "a" * 16
_RELAY_B = "relay-" + "b" * 16
_CERT_A = "-----BEGIN CERTIFICATE-----\nrelay-a\n-----END CERTIFICATE-----\n"
_CERT_B = "-----BEGIN CERTIFICATE-----\nrelay-b\n-----END CERTIFICATE-----\n"


def _body(entries: list[object], poll_seconds: object = 60) -> dict:
    return {"workspace_domain": "host-x.user.us1.example", "relay_endpoints": entries, "poll_seconds": poll_seconds}


def test_parse_assignment_reads_every_relay_endpoint() -> None:
    parsed = parse_assignment(
        _body(
            [
                {"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A},
                {"relay_id": _RELAY_B, "endpoint": "relay-us1b.example:7001", "tls_cert_pem": _CERT_B},
            ]
        )
    )
    assert parsed is not None
    assert parsed.endpoint_by_relay_id == {
        _RELAY_A: ("203.0.113.1", 7000),
        _RELAY_B: ("relay-us1b.example", 7001),
    }
    assert parsed.tls_cert_pem_by_relay_id == {_RELAY_A: _CERT_A, _RELAY_B: _CERT_B}
    assert parsed.poll_seconds == 60


def test_parse_assignment_skips_malformed_entries_but_keeps_good_ones() -> None:
    parsed = parse_assignment(
        _body(
            [
                {"relay_id": _RELAY_A, "endpoint": "no-port", "tls_cert_pem": _CERT_A},
                {"relay_id": "", "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A},
                "not-a-dict",
                {"relay_id": _RELAY_B, "endpoint": "203.0.113.2:7000", "tls_cert_pem": _CERT_B},
            ]
        )
    )
    assert parsed is not None
    assert parsed.endpoint_by_relay_id == {_RELAY_B: ("203.0.113.2", 7000)}


def test_parse_assignment_rejects_bodies_that_are_not_an_assignment() -> None:
    assert parse_assignment(None) is None
    assert parse_assignment({}) is None
    assert parse_assignment({"relay_endpoints": "relay-a"}) is None


def test_parse_assignment_with_no_usable_endpoint_has_no_relay_to_tunnel_to() -> None:
    for body in (_body([]), _body([{"relay_id": _RELAY_A, "endpoint": "nope"}])):
        parsed = parse_assignment(body)
        assert parsed is not None
        assert parsed.endpoint_by_relay_id == {}


def test_parse_assignment_defaults_a_bad_poll_interval() -> None:
    parsed = parse_assignment(
        _body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}], poll_seconds="soon")
    )
    assert parsed is not None
    assert parsed.poll_seconds == DEFAULT_POLL_SECONDS


def test_cached_assignment_round_trips(tmp_path: Path) -> None:
    cache_path = tmp_path / "assignment.json"
    assignment = RelayAssignment(
        media_port=None,
        published_endpoints=[],
        endpoint_by_relay_id={_RELAY_A: ("203.0.113.1", 7000), _RELAY_B: ("203.0.113.2", 7000)},
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_A, _RELAY_B: _CERT_B},
        poll_seconds=45,
    )

    write_cached_assignment(cache_path, assignment)
    restored = read_cached_assignment(cache_path)

    assert restored == assignment


def test_cached_assignment_equals_a_fetched_one_with_unpinned_relays(tmp_path: Path) -> None:
    """Falling back to the cache must not read as an assignment change (which re-converges the tunnels)."""
    cache_path = tmp_path / "assignment.json"
    fetched = parse_assignment(
        _body(
            [
                {"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A},
                {"relay_id": _RELAY_B, "endpoint": "203.0.113.2:7000", "tls_cert_pem": None},
            ]
        )
    )
    assert fetched is not None

    write_cached_assignment(cache_path, fetched)

    assert read_cached_assignment(cache_path) == fetched


def test_read_cached_assignment_handles_missing_and_corrupt_files(tmp_path: Path) -> None:
    assert read_cached_assignment(tmp_path / "absent.json") is None
    corrupt_path = tmp_path / "assignment.json"
    corrupt_path.write_text("{not json")
    assert read_cached_assignment(corrupt_path) is None
    empty_path = tmp_path / "empty.json"
    empty_path.write_text(json.dumps({"relay_endpoints": []}))
    empty = read_cached_assignment(empty_path)
    assert empty is not None
    assert empty.endpoint_by_relay_id == {}


def test_parse_assignment_leaves_out_relays_with_no_certificate_to_pin() -> None:
    """frpc accepts any certificate when it has none to pin, so an unpinned relay must get no tunnel."""
    parsed = parse_assignment(
        _body(
            [
                {"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A},
                {"relay_id": _RELAY_B, "endpoint": "203.0.113.2:7000", "tls_cert_pem": None},
            ]
        )
    )
    only_unpinned = parse_assignment(_body([{"relay_id": _RELAY_B, "endpoint": "203.0.113.2:7000"}]))

    assert parsed is not None
    assert parsed.endpoint_by_relay_id == {_RELAY_A: ("203.0.113.1", 7000)}
    assert only_unpinned is not None
    assert only_unpinned.endpoint_by_relay_id == {}


def test_changed_relay_ids_names_relays_whose_endpoint_or_certificate_moved() -> None:
    relay_c = "relay-" + "c" * 16
    previous = RelayAssignment(
        endpoint_by_relay_id={_RELAY_A: ("203.0.113.1", 7000), _RELAY_B: ("203.0.113.2", 7000)},
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_A, _RELAY_B: _CERT_B},
        poll_seconds=60,
        media_port=None,
        published_endpoints=[],
    )
    current = RelayAssignment(
        endpoint_by_relay_id={
            _RELAY_A: ("203.0.113.1", 7000),
            _RELAY_B: ("203.0.113.2", 7000),
            relay_c: ("203.0.113.3", 7000),
        },
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_B, _RELAY_B: _CERT_B, relay_c: _CERT_A},
        poll_seconds=60,
        media_port=None,
        published_endpoints=[],
    )
    moved = RelayAssignment(
        endpoint_by_relay_id={_RELAY_A: ("203.0.113.1", 7000), _RELAY_B: ("203.0.113.9", 7000)},
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_A, _RELAY_B: _CERT_B},
        poll_seconds=60,
        media_port=None,
        published_endpoints=[],
    )

    # A newly assigned relay is a start, not a restart.
    assert changed_relay_ids(previous, current) == [_RELAY_A]
    assert changed_relay_ids(previous, moved) == [_RELAY_B]
    assert changed_relay_ids(previous, previous) == []


def test_parse_assignment_reads_the_media_port_and_published_endpoints() -> None:
    body = _body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}])
    body["media_port"] = 40123
    body["published_endpoints"] = [
        {"host": "203.0.113.5", "port": 59000, "protocol": "udp", "guest_port": 59000},
        {"host": "203.0.113.5", "port": 59000, "protocol": "TCP", "guest_port": 59000},
        {"host": "203.0.113.5", "port": "many", "protocol": "tcp", "guest_port": 59000},
        {"host": "", "port": 1, "protocol": "tcp", "guest_port": 59000},
        {"host": "203.0.113.5", "port": 5, "protocol": "sctp", "guest_port": 5},
        "junk",
    ]
    parsed = parse_assignment(body)
    assert parsed is not None
    assert parsed.media_port == 40123
    assert parsed.published_endpoints == [
        PublishedEndpoint(host="203.0.113.5", port=59000, protocol="udp", guest_port=59000),
        PublishedEndpoint(host="203.0.113.5", port=59000, protocol="tcp", guest_port=59000),
    ]


def test_parse_assignment_from_an_older_connector_has_no_media_port_and_no_endpoints() -> None:
    parsed = parse_assignment(_body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}]))
    assert parsed is not None
    assert parsed.media_port is None
    assert parsed.published_endpoints == []
    body = _body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}])
    body["media_port"] = None
    body["published_endpoints"] = []
    parsed_null = parse_assignment(body)
    assert parsed_null is not None
    assert parsed_null.media_port is None


def test_parse_assignment_drops_a_media_port_outside_the_port_range() -> None:
    body = _body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}])
    body["media_port"] = 70000
    parsed = parse_assignment(body)
    assert parsed is not None
    assert parsed.media_port is None


def test_cached_assignment_round_trips_the_media_port_and_endpoints(tmp_path: Path) -> None:
    cache_path = tmp_path / "assignment.json"
    assignment = RelayAssignment(
        endpoint_by_relay_id={_RELAY_A: ("203.0.113.1", 7000)},
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_A},
        poll_seconds=45,
        media_port=40123,
        published_endpoints=[PublishedEndpoint(host="203.0.113.5", port=59000, protocol="udp", guest_port=59000)],
    )
    write_cached_assignment(cache_path, assignment)
    assert read_cached_assignment(cache_path) == assignment
    assert json.loads(cache_path.read_text())["media_port"] == 40123


def _pinned_assignment() -> RelayAssignment:
    return RelayAssignment(
        media_port=None,
        published_endpoints=[],
        endpoint_by_relay_id={_RELAY_A: ("203.0.113.1", 7000)},
        tls_cert_pem_by_relay_id={_RELAY_A: _CERT_A},
        poll_seconds=60,
    )


def test_load_assignment_takes_an_answer_with_no_relay_to_pin_over_the_cache(tmp_path: Path) -> None:
    """The connector withdrew the only relay's certificate: the old pin must not keep a tunnel up."""
    cache_path = tmp_path / "assignment.json"
    write_cached_assignment(cache_path, _pinned_assignment())

    with serve_json(_body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": None}])) as url:
        loaded = load_assignment(url, "token", cache_path)

    assert loaded is not None
    assert loaded.endpoint_by_relay_id == {}
    cached = read_cached_assignment(cache_path)
    assert cached is not None
    assert cached.endpoint_by_relay_id == {}


def test_load_assignment_falls_back_to_the_cache_when_the_connector_cannot_be_reached(tmp_path: Path) -> None:
    cache_path = tmp_path / "assignment.json"
    write_cached_assignment(cache_path, _pinned_assignment())

    loaded = load_assignment("http://127.0.0.1:1", "token", cache_path)

    assert loaded == _pinned_assignment()


def test_load_assignment_raises_and_leaves_the_cache_unread_when_the_connector_does_not_recognize_the_relay_token(
    tmp_path: Path,
) -> None:
    cache_path = tmp_path / "assignment.json"
    write_cached_assignment(cache_path, _pinned_assignment())
    connector = FakeConnector({ASSIGNMENT_PATH: [RELAY_TOKEN_UNRECOGNIZED_ANSWER]})

    with serve_connector(connector) as connector_url:
        with pytest.raises(RelayTokenUnrecognizedError, match="no longer recognizes this share's relay token"):
            load_assignment(connector_url, "token", cache_path)

    assert connector.requests == [(ASSIGNMENT_PATH, "Bearer token")]
    # The cache is what a later start falls back to if the connector cannot be reached then.
    assert read_cached_assignment(cache_path) == _pinned_assignment()


@pytest.mark.parametrize(
    "answer",
    [
        (500, {"detail": "internal error"}),
        (503, {"detail": "the connector is restarting"}),
        (429, {"detail": "slow down"}),
        (408, {"detail": "request timeout"}),
        (403, {"detail": "forbidden"}),
        (404, {"detail": "no such route"}),
        (200, {"detail": "not an assignment"}),
        (200, ["not", "an", "assignment"]),
    ],
)
def test_load_assignment_falls_back_to_the_cache_for_every_answer_that_is_neither_an_assignment_nor_a_401(
    tmp_path: Path, answer: tuple[int, object]
) -> None:
    cache_path = tmp_path / "assignment.json"
    write_cached_assignment(cache_path, _pinned_assignment())
    connector = FakeConnector({ASSIGNMENT_PATH: [answer]})

    with serve_connector(connector) as connector_url:
        loaded = load_assignment(connector_url, "token", cache_path)

    assert loaded == _pinned_assignment()
    assert connector.requested_paths() == [ASSIGNMENT_PATH]


def test_load_assignment_answers_what_the_connector_said_when_the_cache_cannot_be_written(tmp_path: Path) -> None:
    # A file where the cache's directory belongs refuses the write, for any user.
    (tmp_path / "state").write_text("")
    cache_path = tmp_path / "state" / "assignment.json"

    with serve_json(_body([{"relay_id": _RELAY_A, "endpoint": "203.0.113.1:7000", "tls_cert_pem": _CERT_A}])) as url:
        loaded = load_assignment(url, "token", cache_path)

    assert loaded == _pinned_assignment()
