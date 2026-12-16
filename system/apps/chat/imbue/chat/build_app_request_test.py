import re
from pathlib import Path

import pytest

from imbue.chat.build_app_request import BUILD_APP_REPLY
from imbue.chat.build_app_request import BUILD_APP_REQUEST_BLOCK
from imbue.chat.build_app_request import BUILD_APP_REQUEST_TEXT
from imbue.chat.build_app_request import with_build_app_request_block
from imbue.chat.build_app_request import without_build_app_request_block

_REPO_ROOT = Path(__file__).parents[5]
_ONBOARDING_POINTERS = _REPO_ROOT / "system" / "libs" / "workspace_ui" / "src" / "onboarding_pointers.ts"


def test_the_request_goes_behind_the_block_that_carries_its_reply() -> None:
    delivered = with_build_app_request_block(BUILD_APP_REQUEST_TEXT)

    assert delivered == f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"
    assert f"```\n{BUILD_APP_REPLY}\n```\n" in BUILD_APP_REQUEST_BLOCK


def test_the_request_typed_with_space_around_it_counts_as_the_request() -> None:
    assert with_build_app_request_block(" Can you help me build an app?\n") == (
        f"{BUILD_APP_REQUEST_BLOCK} Can you help me build an app?\n"
    )


@pytest.mark.parametrize(
    "message",
    [
        "Can you help me build an app? A todo list, please.",
        "can you help me build an app?",
        "Can you help me connect my data?",
        f"{BUILD_APP_REQUEST_TEXT}\n\nSee attachment here: ![a](/uploads/1/a.png)",
        "",
    ],
)
def test_any_other_message_is_handed_over_as_it_is(message: str) -> None:
    assert with_build_app_request_block(message) == message


def test_text_handed_back_to_a_composer_loses_every_block_and_keeps_the_rest() -> None:
    delivered = with_build_app_request_block(BUILD_APP_REQUEST_TEXT)

    assert without_build_app_request_block(f"first\n{delivered}\n[from: bob] {delivered}") == (
        f"first\n{BUILD_APP_REQUEST_TEXT}\n[from: bob] {BUILD_APP_REQUEST_TEXT}"
    )
    assert without_build_app_request_block("Reply with anything.\nhello") == "Reply with anything.\nhello"


@pytest.mark.frontend
def test_the_checklist_sends_the_words_the_chat_app_answers() -> None:
    """The checklist's request comes from the shared page library, and the chat app matches the words it delivers:
    one contract kept in two files."""
    source = _ONBOARDING_POINTERS.read_text()

    (sent,) = re.findall(r'^export const BUILD_APP_REQUEST_TEXT = "([^"]*)";$', source, flags=re.MULTILINE)
    assert sent == BUILD_APP_REQUEST_TEXT
