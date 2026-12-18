from collections.abc import Callable
from typing import Final

import pytest

from inbox_app.contract_cases import ContractAnswer
from inbox_app.contract_cases import ContractMismatchError
from inbox_app.contract_cases import ContractRequest
from inbox_app.contract_cases import ContractSequence
from inbox_app.contract_cases import replay_sequence

_LISTED_ENTRY: Final[dict[str, object]] = {"notification_id": "msg-a", "viewed_at": None}


def _listing_sequence(expected_entries: list[object]) -> ContractSequence:
    return ContractSequence.model_validate(
        {
            "name": "one listing",
            "calls": [
                {
                    "side": "owner",
                    "identity": "owner",
                    "method": "GET",
                    "operation": "entries",
                    "status": 200,
                    "answer": {"entries": expected_entries},
                }
            ],
        }
    )


def _answering(body: dict[str, object]) -> Callable[[ContractRequest], ContractAnswer]:
    return lambda request: ContractAnswer(status=200, body=body)


def test_an_object_in_a_list_matches_with_a_member_the_case_does_not_name() -> None:
    # A member the app gains in a later revision of v1 must not break the cases written before it.
    answered: dict[str, object] = {"entries": [{**_LISTED_ENTRY, "priority": "high"}]}

    replay_sequence(_listing_sequence([_LISTED_ENTRY]), _answering(answered), is_through_shell=False)


@pytest.mark.parametrize(
    "answered_entries",
    [
        [{"notification_id": "msg-a"}],
        [{"notification_id": "msg-b", "viewed_at": None}],
        [_LISTED_ENTRY, _LISTED_ENTRY],
        [],
    ],
)
def test_an_object_in_a_list_still_needs_every_member_the_case_names(answered_entries: list[object]) -> None:
    with pytest.raises(ContractMismatchError):
        replay_sequence(
            _listing_sequence([_LISTED_ENTRY]), _answering({"entries": answered_entries}), is_through_shell=False
        )
