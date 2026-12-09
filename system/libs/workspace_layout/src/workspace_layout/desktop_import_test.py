from datetime import datetime
from datetime import timezone

import pytest
from imbue.app_sdk.identity import RequestIdentity

from workspace_layout.desktop_import import arrangement_participant_of_client
from workspace_layout.desktop_import import arrangement_participant_of_identity
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import UserId
from workspace_layout.records import ClientRecord

_SEEN = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _client(participant: str | None, user_id: str | None) -> ClientRecord:
    return ClientRecord(
        id=ClientId("c-8813"),
        last_seen=_SEEN,
        participant=ParticipantKey(participant) if participant is not None else None,
        user_id=UserId(user_id) if user_id is not None else None,
    )


@pytest.mark.parametrize(
    ("participant", "user_id", "expected"),
    [
        # The owner's clients: before sharing, after sharing under their account, and from before the key was kept.
        ("owner", None, "owner"),
        ("user:user-owner-8813", None, "owner"),
        (None, None, "owner"),
        # A visitor's client records their user id beside their key.
        ("user:user-alice-8813", "user-alice-8813", "user:user-alice-8813"),
        # A visiting agent's grant belongs to the workspace it was granted in.
        ("agent:grant-8813", None, None),
    ],
)
def test_a_client_takes_the_arrangement_of_the_person_it_is(
    participant: str | None, user_id: str | None, expected: str | None
) -> None:
    assert arrangement_participant_of_client(_client(participant, user_id)) == expected


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        (RequestIdentity(owner=True), "owner"),
        (RequestIdentity(owner=True, user_id="user-owner-8813", email="o@example.com"), "owner"),
        (RequestIdentity(owner=False, user_id="user-alice-8813", email="a@example.com"), "user:user-alice-8813"),
        (RequestIdentity(owner=False, agent_id="grant-8813"), None),
    ],
)
def test_a_requester_takes_the_arrangement_their_client_would(identity: RequestIdentity, expected: str | None) -> None:
    assert arrangement_participant_of_identity(identity) == expected
