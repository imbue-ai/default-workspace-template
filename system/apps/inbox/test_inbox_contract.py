"""The inbox app answers every case of its contract (``contract/v1/cases.json``), called directly.

A failure here means the app no longer serves the contract its sender and its clients are written against: each
would read the inbox as missing, or misread it. A change to what a route means takes a new version beside ``v1``.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

from inbox_app.contract_cases import ContractAnswer
from inbox_app.contract_cases import ContractMismatchError
from inbox_app.contract_cases import ContractRequest
from inbox_app.contract_cases import ContractSequence
from inbox_app.contract_cases import format_settings_toml
from inbox_app.contract_cases import load_contract_cases
from inbox_app.contract_cases import replay_sequence
from inbox_app.server import SETTINGS_FILE_NAME
from inbox_app.server import create_app
from inbox_app.server import open_inbox_store

CASES = load_contract_cases(Path(__file__).parent / "contract" / "v1" / "cases.json")


def test_the_cases_are_of_the_version_the_app_serves() -> None:
    assert CASES.version == "v1"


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


@pytest.mark.parametrize("sequence", CASES.sequences, ids=lambda sequence: sequence.name)
def test_the_app_answers_the_contract_case(sequence: ContractSequence, tmp_path: Path) -> None:
    data_directory = tmp_path / "inbox"
    if sequence.settings:
        data_directory.mkdir()
        (data_directory / SETTINGS_FILE_NAME).write_text(format_settings_toml(sequence.settings))
    client = create_app(open_inbox_store(data_directory)).test_client()

    def send(request: ContractRequest) -> ContractAnswer:
        response = client.open(
            request.app_path,
            method=request.method,
            query_string=request.query,
            data=request.body_text,
            content_type=None if request.body_text is None else "application/json",
            headers=request.headers,
        )
        return ContractAnswer(status=response.status_code, body=response.get_json(silent=True))

    replay_sequence(sequence, send, is_through_shell=False)
