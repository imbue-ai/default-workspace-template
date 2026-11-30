import pytest

from imbue.chat.naming import canonical_agent_name
from imbue.chat.naming import first_free_numbered_name
from imbue.chat.naming import first_free_title
from imbue.chat.naming import is_minted_chat_name
from imbue.chat.naming import is_name_conflict


def test_canonical_agent_name_dashes_spaces_and_strips_specials() -> None:
    assert canonical_agent_name("Chat 2") == "Chat-2"
    assert canonical_agent_name("hello world!") == "hello-world"
    assert canonical_agent_name("  My   planning  chat  ") == "My-planning-chat"


def test_canonical_agent_name_preserves_an_already_true_name() -> None:
    assert canonical_agent_name("Chat-2") == "Chat-2"
    assert canonical_agent_name("rich-stylish-sawfish") == "rich-stylish-sawfish"


def test_canonical_agent_name_never_starts_or_ends_with_a_dash_or_underscore() -> None:
    assert canonical_agent_name("-hello-") == "hello"
    assert canonical_agent_name("_hello_") == "hello"
    assert canonical_agent_name(" - hello - ") == "hello"


def test_canonical_agent_name_is_empty_when_nothing_usable_remains() -> None:
    assert canonical_agent_name("!!!") == ""
    assert canonical_agent_name("   ") == ""
    assert canonical_agent_name("") == ""


def test_first_free_numbered_name_starts_at_one_on_an_empty_machine() -> None:
    assert first_free_numbered_name("Chat", ()) == "Chat 1"


def test_first_free_numbered_name_fills_the_gap_a_destroyed_object_left() -> None:
    assert first_free_numbered_name("Chat", ("Chat 1", "Chat 3")) == "Chat 2"


def test_first_free_numbered_name_counts_past_a_full_run() -> None:
    assert first_free_numbered_name("Terminal", ("Terminal 1", "Terminal 2")) == "Terminal 3"


def test_first_free_numbered_name_collides_by_canonical_form() -> None:
    # An agent whose TRUE name is Chat-2 blocks "Chat 2": the display name
    # would canonicalize onto it, which is exactly the collision mngr rejects.
    assert first_free_numbered_name("Chat", ("Chat-2", "Chat 1")) == "Chat 3"


def test_first_free_numbered_name_matches_case_insensitively() -> None:
    # A user who renamed something to "chat 1" by hand still blocks the slot.
    assert first_free_numbered_name("Chat", ("chat 1", " CHAT 2 ")) == "Chat 3"


def test_first_free_numbered_name_ignores_other_words_and_near_misses() -> None:
    assert first_free_numbered_name("Chat", ("Terminal 1", "Chat", "Chat 1a", "MyChat 1")) == "Chat 1"


def test_first_free_title_is_the_title_itself_when_no_taken_name_collides_with_it() -> None:
    assert first_free_title("Updates", ("Chat 1", "Updates notes")) == "Updates"


def test_first_free_title_takes_the_first_free_number_from_two_when_the_title_is_taken() -> None:
    assert first_free_title("Updates", ("Updates",)) == "Updates 2"
    assert first_free_title("Updates", ("Updates", "Updates 2", "Updates 4")) == "Updates 3"


def test_first_free_title_collides_by_canonical_form_as_a_minted_name_does() -> None:
    # A true name "Morning-digest" holds the title "Morning digest", and "morning digest 2" its second number.
    assert first_free_title("Morning digest", ("Morning-digest", "morning digest 2")) == "Morning digest 3"


def test_is_name_conflict_compares_canonical_forms_case_insensitively() -> None:
    assert is_name_conflict("chat 2", ("Chat-2",))
    assert is_name_conflict("Chat 2", ("chat 2",))
    assert not is_name_conflict("Chat 2", ("Chat-21", "Chat 1"))


@pytest.mark.parametrize("name", ["Chat 1", "Chat 12"])
def test_is_minted_chat_name_accepts_exactly_what_first_free_numbered_name_mints(name: str) -> None:
    assert is_minted_chat_name(name)


@pytest.mark.parametrize(
    "name", ["chat 1", "Chat 0", "Chat 01", "Chat-1", "Chat 1 notes", "Rome trip: plan", "Welcome"]
)
def test_is_minted_chat_name_rejects_any_other_name(name: str) -> None:
    assert not is_minted_chat_name(name)
