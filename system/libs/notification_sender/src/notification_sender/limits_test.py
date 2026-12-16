"""Tests for the limits the inbox copy of a notification is fitted to: the id rule, trimmed text, and a destination
sent whole or not at all."""

import pytest

from notification_sender.limits import destination_for_inbox, is_valid_id, trim_text


@pytest.mark.parametrize(
    ("value", "is_valid"),
    [
        ("a", True),
        ("a" * 128, True),
        ("a" * 129, False),
        ("-a", False),
        ("a/b", False),
        ("885711ec07bf47239d71294e1534330b", True),
        ("../approve/req-7", False),
        ("msg-0.1_2:3", True),
        ("", False),
        ("a\n", False),
    ],
)
def test_an_id_follows_the_connectors_rule(value: str, is_valid: bool) -> None:
    # Breaks: an id the connector refuses with 422 is queued anyway, or a path-like id reaches a file name.
    assert is_valid_id(value) is is_valid


def test_a_title_over_the_limit_keeps_its_first_characters_and_ends_in_an_ellipsis() -> (
    None
):
    title = "".join(chr(ord("a") + index % 26) for index in range(201))

    trimmed = trim_text(title, 200)

    assert len(trimmed) == 200
    assert trimmed[:199] == title[:199]
    assert trimmed[-1] == "…"


def test_a_message_at_the_limit_is_unchanged() -> None:
    message = "m" * 2000

    assert trim_text(message, 2000) == message


def test_a_destination_within_the_limits_is_sent_whole() -> None:
    destination = {f"key{index}": "v" * 1000 for index in range(10)}
    destination["k" * 100] = destination.pop("key9")

    assert destination_for_inbox(destination) == destination


@pytest.mark.parametrize(
    "destination",
    [
        pytest.param({f"key{index}": "v" for index in range(11)}, id="eleven pairs"),
        pytest.param({"": "v"}, id="an empty key"),
        pytest.param({"k" * 101: "v"}, id="a key of 101 characters"),
        pytest.param({"type": "v" * 1001}, id="a value of 1001 characters"),
    ],
)
def test_a_destination_over_the_limits_is_sent_as_null_rather_than_cut(
    destination: dict[str, str],
) -> None:
    # Breaks: a destination cut to fit would open the wrong page when clicked.
    assert destination_for_inbox(destination) is None


def test_no_destination_stays_none() -> None:
    assert destination_for_inbox(None) is None
