from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from inbox_app.errors import InvalidValueError
from inbox_app.errors import InvalidValueKind
from inbox_app.values import read_agent_message
from inbox_app.values import read_chat_read
from inbox_app.values import read_list_query
from inbox_app.values import read_notification_id
from inbox_app.values import read_notification_ids


def _add_body(**changes: object) -> dict[str, object]:
    body: dict[str, object] = {
        "notification_id": "msg-1",
        "chat_id": "chat-1",
        "title": "Build finished",
        "message": "The release build passed.",
        "destination": {"app": "chat", "chat_id": "chat-1"},
        "sent_at": "2026-12-17T10:00:00Z",
        "is_watched": False,
    }
    body.update(changes)
    return body


def _refusal_kind(body: object) -> InvalidValueKind:
    with pytest.raises(InvalidValueError) as raised:
        read_agent_message(body)
    return raised.value.kind


@pytest.mark.parametrize("notification_id", ["msg-1", "a:b"])
def test_id_rule_admits_an_id_of_the_rule(notification_id: str) -> None:
    assert read_notification_id(notification_id) == notification_id


@pytest.mark.parametrize("notification_id", [".x", "a" * 129, "", "a\u0000", "a\n", 7, None])
def test_id_rule_refuses_an_id_that_breaks_it_as_malformed(notification_id: object) -> None:
    with pytest.raises(InvalidValueError) as raised:
        read_notification_id(notification_id)
    assert raised.value.kind == InvalidValueKind.MALFORMED


def test_time_keeps_microseconds_and_reads_as_utc() -> None:
    message = read_agent_message(_add_body(sent_at="2026-12-17T11:00:00.123456+01:00"))
    assert message.sent_at == datetime(2026, 12, 17, 10, 0, 0, 123456, tzinfo=timezone.utc)
    assert message.sent_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize("sent_at", ["2026-12-17T10:00:00", "yesterday", 1734429600])
def test_time_without_an_offset_or_not_a_time_is_malformed(sent_at: object) -> None:
    assert _refusal_kind(_add_body(sent_at=sent_at)) == InvalidValueKind.MALFORMED


@pytest.mark.parametrize(
    "sent_at",
    ["9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-00:01"],
    ids=["latest-time-far-behind-utc", "earliest-time-ahead-of-utc", "latest-time-a-minute-behind-utc"],
)
def test_time_that_converts_to_utc_outside_the_date_range_is_malformed(sent_at: str) -> None:
    assert _refusal_kind(_add_body(sent_at=sent_at)) == InvalidValueKind.MALFORMED
    with pytest.raises(InvalidValueError) as raised:
        read_chat_read({"chat_id": "c", "looked_at": sent_at})
    assert raised.value.kind == InvalidValueKind.MALFORMED


def test_sizes_admit_a_title_of_200_code_points_of_emoji() -> None:
    assert read_agent_message(_add_body(title="\U0001f600" * 200)).title == "\U0001f600" * 200


def test_sizes_admit_every_member_at_its_limit() -> None:
    destination = {f"{index:03d}" + "k" * 97: "v" * 1000 for index in range(10)}
    message = read_agent_message(_add_body(message="m" * 2000, destination=destination))
    assert len(message.message) == 2000
    assert message.destination == destination


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "\U0001f600" * 201},
        {"message": "m" * 2001},
        {"destination": {f"key-{index}": "v" for index in range(11)}},
        {"destination": {"k" * 101: "v"}},
        {"destination": {"app": "v" * 1001}},
    ],
    ids=["title-201", "message-2001", "destination-11-members", "key-101", "value-1001"],
)
def test_sizes_refuse_a_member_over_its_size_as_over_limit(changes: dict[str, object]) -> None:
    assert _refusal_kind(_add_body(**changes)) == InvalidValueKind.OVER_LIMIT


@pytest.mark.parametrize(
    "body",
    [
        _add_body(message=""),
        _add_body(destination={"": "v"}),
        _add_body(destination={"app": 1}),
        _add_body(destination=["app"]),
        _add_body(chat_id=".x"),
        _add_body(notification_id=""),
        _add_body(is_watched=1),
        _add_body(title=None),
        {key: value for key, value in _add_body().items() if key != "destination"},
        [],
        "{}",
    ],
    ids=[
        "empty-message",
        "empty-key",
        "value-not-a-string",
        "destination-not-an-object",
        "chat-id-breaks-the-rule",
        "empty-id",
        "watched-not-a-bool",
        "title-null",
        "destination-missing",
        "a-list",
        "a-string",
    ],
)
def test_sizes_and_forms_refuse_a_malformed_add(body: object) -> None:
    assert _refusal_kind(body) == InvalidValueKind.MALFORMED


def test_sizes_admit_an_empty_chat_id_empty_title_and_null_destination() -> None:
    message = read_agent_message(_add_body(chat_id="", title="", destination=None))
    assert (message.chat_id, message.title, message.destination) == ("", "", None)


def test_repair_replaces_nul_and_a_lone_surrogate_in_text_with_the_replacement_character() -> None:
    message = read_agent_message(
        _add_body(title="a\u0000b\ud800c", message="\udfffm", destination={"k\u0000": "v\ud83d"})
    )
    assert message.title == "a�b�c"
    assert message.message == "�m"
    assert message.destination == {"k�": "v�"}


def test_unknown_members_are_ignored() -> None:
    assert read_agent_message(_add_body(kind="x")).notification_id == "msg-1"


def test_chat_read_answers_its_chat_and_time() -> None:
    assert read_chat_read({"chat_id": "c", "looked_at": "2026-12-17T10:00:00Z", "extra": 1}) == (
        "c",
        datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc),
    )


@pytest.mark.parametrize(
    "body",
    [
        {"chat_id": "", "looked_at": "2026-12-17T10:00:00Z"},
        {"chat_id": "c", "looked_at": "2026-12-17T10:00:00"},
        {"chat_id": "c"},
        "c",
    ],
    ids=["empty-chat-id", "no-offset", "no-time", "not-an-object"],
)
def test_chat_read_refuses_a_malformed_body(body: object) -> None:
    with pytest.raises(InvalidValueError) as raised:
        read_chat_read(body)
    assert raised.value.kind == InvalidValueKind.MALFORMED


def test_notification_ids_are_deduplicated_in_order() -> None:
    assert read_notification_ids({"notification_ids": ["b", "a", "b", "r"]}) == ("b", "a", "r")


def test_notification_ids_admit_200() -> None:
    assert len(read_notification_ids({"notification_ids": [f"id-{index}" for index in range(200)]})) == 200


@pytest.mark.parametrize(
    "body",
    [
        {"notification_ids": []},
        {"notification_ids": [f"id-{index}" for index in range(201)]},
        {"notification_ids": ["a", ".bad"]},
        {"notification_ids": "a"},
        {},
    ],
    ids=["none", "201", "one-bad-id", "not-a-list", "missing"],
)
def test_notification_ids_refuse_a_malformed_body(body: object) -> None:
    with pytest.raises(InvalidValueError) as raised:
        read_notification_ids(body)
    assert raised.value.kind == InvalidValueKind.MALFORMED


def test_list_query_defaults_to_the_start_and_200() -> None:
    assert read_list_query(after=None, limit=None) == ("", 200)


def test_list_query_reads_its_values() -> None:
    assert read_list_query(after="abc.1.0", limit="1") == ("abc.1.0", 1)


@pytest.mark.parametrize("limit", ["0", "201", "x", "-1", " 5", "1.5", ""])
def test_list_query_refuses_a_limit_out_of_range(limit: str) -> None:
    with pytest.raises(InvalidValueError) as raised:
        read_list_query(after=None, limit=limit)
    assert raised.value.kind == InvalidValueKind.MALFORMED
