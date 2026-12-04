"""Tests for the reactor that surfaces an app-launched chat's window: once, to the clients connected when it can."""

import json
from pathlib import Path

import pytest
from workspace_layout.errors import ShellAnswerMalformedError
from workspace_layout.errors import ShellOpError
from workspace_layout.errors import ShellUnreachableError
from workspace_layout.ops import ShowArgs
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import WindowPath
from workspace_layout.testing import FakeShell
from workspace_layout.testing import connected_client

from imbue.chat.auto_open import AutoOpenLedger
from imbue.chat.auto_open import AutoOpenReactor
from imbue.chat.auto_open import is_auto_open_labeled
from imbue.chat.primitives import ChatId
from imbue.chat.shell_client import chat_show_args

_LABELED = {"assist": "true"}


def _reactor(shell: FakeShell, ledger: AutoOpenLedger | None = None) -> AutoOpenReactor:
    return AutoOpenReactor(ledger=ledger if ledger is not None else AutoOpenLedger(path=None), shell=shell)


def _shown(chat_id: str, client_id: str) -> ShowArgs:
    """The show the reactor owes a chat for one client: the chat root on the chat, with no other path counting as
    showing it and no window to repoint, so the shell raises a window already there, else takes the pinned window,
    else opens one."""
    return chat_show_args(WindowPath(f"/?chat={chat_id}"), showing=(), repoint=(), client_id=ClientId(client_id))


def test_only_the_two_auto_open_labels_ask_for_a_window() -> None:
    assert is_auto_open_labeled({"assist": "true"})
    assert is_auto_open_labeled({"auto_open": "true", "user_created": "true"})
    assert not is_auto_open_labeled({"assist": "false"})
    assert not is_auto_open_labeled({"user_created": "true"})


def test_a_labeled_chat_is_opened_once_in_every_connected_client_and_recorded() -> None:
    shell = FakeShell(clients=[connected_client("c1"), connected_client("c2")])
    reactor = _reactor(shell)

    reactor.note_appeared(ChatId("chat-1"), _LABELED)
    reactor.flush()
    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))
    assert reactor.pending_chat_ids() == set()


def test_an_unlabeled_chat_is_ignored() -> None:
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = _reactor(shell)

    reactor.note_appeared(ChatId("chat-1"), {"user_created": "true"})
    reactor.flush()

    assert shell.shows == []
    assert not reactor.ledger.is_delivered(ChatId("chat-1"))


def test_with_no_client_the_open_is_held_until_one_arrives() -> None:
    """The app starts the chat while the user is still on their way in; the open must wait for them."""
    shell = FakeShell()
    reactor = _reactor(shell)
    reactor.note_appeared(ChatId("chat-1"), _LABELED)

    reactor.flush()
    assert shell.shows == []
    assert reactor.pending_chat_ids() == {ChatId("chat-1")}
    assert not reactor.ledger.is_delivered(ChatId("chat-1"))

    shell.clients = [connected_client("c1")]
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))


def test_a_refused_show_keeps_the_chat_pending() -> None:
    shell = FakeShell(clients=[connected_client("c1")], refused_client_ids=[ClientId("c1")])
    reactor = _reactor(shell)
    reactor.note_appeared(ChatId("chat-1"), _LABELED)

    reactor.flush()

    assert reactor.pending_chat_ids() == {ChatId("chat-1")}
    assert not reactor.ledger.is_delivered(ChatId("chat-1"))


@pytest.mark.parametrize(
    ("error", "level"),
    [
        (ShellUnreachableError("the shell is restarting"), "INFO"),
        # A contract mismatch rather than a restarting shell.
        (ShellAnswerMalformedError("the shell answered []"), "WARNING"),
    ],
    ids=["unreachable", "malformed"],
)
def test_a_show_the_shell_did_not_carry_out_keeps_the_chat_pending_and_the_next_flush_retries_it(
    error: ShellOpError, level: str, loguru_records: list[str]
) -> None:
    shell = FakeShell(clients=[connected_client("c1")], error=error)
    reactor = _reactor(shell)
    reactor.note_appeared(ChatId("chat-1"), _LABELED)

    reactor.flush()
    assert reactor.pending_chat_ids() == {ChatId("chat-1")}
    assert not reactor.ledger.is_delivered(ChatId("chat-1"))
    assert any(record.startswith(f"{level} ") and str(error) in record for record in loguru_records)

    shell.error = None
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c1")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))


def test_a_client_list_the_shell_could_not_give_keeps_the_chat_held_without_ending_the_flush(
    loguru_records: list[str],
) -> None:
    """The flush thread's own catch does not cover a failed listing, so it must be answered here: an escape would
    end the thread and silently stop surfacing every window. A listing that is not one is a contract mismatch, not a
    restarting shell, so it is a warning."""
    shell = FakeShell(
        clients=[connected_client("c1")], listing_error=ShellAnswerMalformedError("the shell answered []")
    )
    reactor = _reactor(shell)
    reactor.note_appeared(ChatId("chat-1"), _LABELED)

    reactor.flush()
    assert shell.shows == []
    assert reactor.pending_chat_ids() == {ChatId("chat-1")}
    assert any(record.startswith("WARNING ") and "the shell answered []" in record for record in loguru_records)

    shell.listing_error = None
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1")]


def test_one_client_that_is_shown_the_chat_delivers_it_though_another_refused() -> None:
    shell = FakeShell(clients=[connected_client("c1"), connected_client("c2")], refused_client_ids=[ClientId("c1")])
    reactor = _reactor(shell)
    reactor.note_appeared(ChatId("chat-1"), _LABELED)

    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))
    assert reactor.pending_chat_ids() == set()


def test_a_delivered_chat_survives_a_ledger_reload(tmp_path: Path) -> None:
    """The update run restarts this app; the window it already surfaced must not pop again."""
    path = tmp_path / "ledger.json"
    first = _reactor(FakeShell(clients=[connected_client("c1")]), AutoOpenLedger(path=path))
    first.note_appeared(ChatId("chat-1"), _LABELED)
    first.flush()

    shell = FakeShell(clients=[connected_client("c1")])
    second = _reactor(shell, AutoOpenLedger(path=path))
    second.note_appeared(ChatId("chat-1"), _LABELED)
    second.flush()

    assert shell.shows == []


def test_the_startup_seed_holds_every_undelivered_chat_the_ledger_does_not_name() -> None:
    """A labeled chat nobody was shown is still owed its window after a restart, however long it has
    waited; one the ledger names is left as the saved layout has it and never pops later."""
    ledger = AutoOpenLedger(path=None)
    ledger.mark_delivered(ChatId("delivered"))
    shell = FakeShell()
    reactor = _reactor(shell, ledger)

    reactor.seed_at_startup(
        {ChatId("waiting"): _LABELED, ChatId("delivered"): _LABELED, ChatId("plain"): {"user_created": "true"}},
    )

    assert reactor.pending_chat_ids() == {ChatId("waiting")}
    assert not ledger.is_delivered(ChatId("plain"))
    shell.clients = [connected_client("c1")]
    reactor.flush()
    assert shell.shows == [_shown("waiting", "c1")]


def test_a_chat_owed_its_window_stays_owed_across_restarts_until_it_is_shown(tmp_path: Path) -> None:
    """The chat carries no auto-open label, so nothing but the ledger tells a restarted app that it is owed a window."""
    path = tmp_path / "ledger.json"
    first = _reactor(FakeShell(), AutoOpenLedger(path=path))
    first.seed_at_startup({})
    first.request_open(ChatId("chat-1"))

    shell = FakeShell()
    second = _reactor(shell, AutoOpenLedger(path=path))
    second.seed_at_startup({ChatId("chat-1"): {"user_created": "true"}})
    assert second.pending_chat_ids() == {ChatId("chat-1")}
    shell.clients = [connected_client("c1")]
    second.flush()

    third = _reactor(shell, AutoOpenLedger(path=path))
    third.seed_at_startup({ChatId("chat-1"): {"user_created": "true"}})
    third.flush()
    assert shell.shows == [_shown("chat-1", "c1")]
    assert third.pending_chat_ids() == set()


def test_a_workspace_with_no_ledger_adopts_what_it_already_has_instead_of_popping_every_window(
    tmp_path: Path,
) -> None:
    """The first boot that keeps a ledger meets every chat the app ever labeled here, going back to
    the workspace's first day, and cannot tell the one owed a window from the rest -- so it opens none
    of them, and leaves the ledger the next boot reads for real."""
    path = tmp_path / "ledger.json"
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = _reactor(shell, AutoOpenLedger(path=path))

    reactor.seed_at_startup(
        {ChatId("old-1"): _LABELED, ChatId("old-2"): _LABELED, ChatId("plain"): {"user_created": "true"}}
    )
    reactor.flush()

    assert shell.shows == []
    assert path.exists()

    next_boot = _reactor(shell, AutoOpenLedger(path=path))
    next_boot.seed_at_startup({ChatId("old-1"): _LABELED, ChatId("old-2"): _LABELED, ChatId("since"): _LABELED})
    next_boot.flush()

    assert shell.shows == [_shown("since", "c1")]


def test_a_fresh_workspace_adopting_nothing_still_leaves_a_ledger_behind(tmp_path: Path) -> None:
    """Without the file the next boot cannot tell "nothing was ever delivered here" from "the record
    is gone", and would adopt away the very chat this feature exists to surface."""
    path = tmp_path / "ledger.json"
    shell = FakeShell()
    reactor = _reactor(shell, AutoOpenLedger(path=path))

    reactor.seed_at_startup({})

    assert path.exists()
    assert AutoOpenLedger(path=path).is_history_known


def test_a_removed_chat_is_forgotten_everywhere(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    ledger = AutoOpenLedger(path=path)
    reactor = _reactor(FakeShell(), ledger)
    reactor.seed_at_startup({})
    reactor.note_appeared(ChatId("pending"), _LABELED)
    ledger.mark_delivered(ChatId("done"))

    reactor.forget(ChatId("pending"))
    reactor.forget(ChatId("done"))

    assert reactor.pending_chat_ids() == set()
    assert not ledger.is_delivered(ChatId("done"))
    reloaded = AutoOpenLedger(path=path)
    assert reloaded.owed_chat_ids() == set()
    assert not reloaded.is_delivered(ChatId("done"))


def test_a_chat_already_shown_asked_to_be_shown_again_is_shown_on_every_client_and_recorded() -> None:
    """A recurring chat is owed a window for each recurrence, not once for its life."""
    shell = FakeShell(clients=[connected_client("c1"), connected_client("c2")])
    reactor = _reactor(shell)
    reactor.request_open(ChatId("chat-1"))
    reactor.flush()

    reactor.request_open_again(ChatId("chat-1"))
    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")] * 2
    assert reactor.ledger.is_delivered(ChatId("chat-1"))
    assert reactor.pending_chat_ids() == set()


def test_a_chat_asked_to_be_shown_again_with_no_client_is_held_until_one_arrives() -> None:
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = _reactor(shell)
    reactor.request_open(ChatId("chat-1"))
    reactor.flush()
    shell.clients = []

    reactor.request_open_again(ChatId("chat-1"))
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1")]
    assert reactor.pending_chat_ids() == {ChatId("chat-1")}

    shell.clients = [connected_client("c2")]
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))


def test_a_chat_asked_to_be_shown_again_twice_before_a_flush_is_shown_once() -> None:
    """Several recurrences that pass before the window can be raised raise it once."""
    shell = FakeShell(clients=[connected_client("c1"), connected_client("c2")])
    reactor = _reactor(shell)
    reactor.request_open(ChatId("chat-1"))
    reactor.flush()
    shell.shows.clear()

    reactor.request_open_again(ChatId("chat-1"))
    reactor.request_open_again(ChatId("chat-1"))
    reactor.flush()
    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]


def test_a_chat_asked_to_be_shown_again_while_its_first_window_is_owed_is_shown_once() -> None:
    shell = FakeShell(clients=[connected_client("c1"), connected_client("c2")])
    reactor = _reactor(shell)
    reactor.request_open(ChatId("chat-1"))

    reactor.request_open_again(ChatId("chat-1"))
    reactor.flush()
    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]
    assert reactor.ledger.is_delivered(ChatId("chat-1"))


def test_a_chat_asked_to_be_shown_again_with_no_client_is_still_owed_its_window_after_a_restart(
    tmp_path: Path,
) -> None:
    """A recurring chat's agent carries no auto-open label, so only the ledger tells a restarted app that the
    window of a recurrence is still owed."""
    path = tmp_path / "ledger.json"
    shell = FakeShell(clients=[connected_client("c1")])
    first = _reactor(shell, AutoOpenLedger(path=path))
    first.seed_at_startup({})
    first.request_open(ChatId("chat-1"))
    first.flush()
    shell.clients = []
    first.request_open_again(ChatId("chat-1"))
    first.flush()

    second = _reactor(shell, AutoOpenLedger(path=path))
    second.seed_at_startup({ChatId("chat-1"): {"user_created": "true"}})
    assert second.pending_chat_ids() == {ChatId("chat-1")}
    shell.clients = [connected_client("c2")]
    second.flush()

    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c2")]
    assert AutoOpenLedger(path=path).is_delivered(ChatId("chat-1"))


def test_a_chat_asked_to_be_shown_again_is_not_recorded_as_shown_on_disk_until_it_is_shown_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ledger.json"
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = _reactor(shell, AutoOpenLedger(path=path))
    reactor.request_open(ChatId("chat-1"))
    reactor.flush()

    shell.clients = []
    reactor.request_open_again(ChatId("chat-1"))
    reactor.flush()
    assert not AutoOpenLedger(path=path).is_delivered(ChatId("chat-1"))

    shell.clients = [connected_client("c1")]
    reactor.flush()
    assert shell.shows == [_shown("chat-1", "c1"), _shown("chat-1", "c1")]
    assert AutoOpenLedger(path=path).is_delivered(ChatId("chat-1"))


def test_a_chat_already_shown_asked_to_be_opened_is_not_shown_again() -> None:
    """Only a request to show it again re-owes a shown chat its window."""
    shell = FakeShell(clients=[connected_client("c1")])
    reactor = _reactor(shell)
    reactor.request_open(ChatId("chat-1"))
    reactor.flush()

    reactor.request_open(ChatId("chat-1"))
    reactor.flush()

    assert shell.shows == [_shown("chat-1", "c1")]
    assert reactor.pending_chat_ids() == set()


@pytest.mark.parametrize(
    "contents",
    [["chat-1"], {"delivered": ["chat-1"], "owed": "chat-2"}],
    ids=["not_an_object", "owed_not_a_list"],
)
def test_a_ledger_of_the_wrong_shape_starts_empty_and_says_its_history_is_gone(
    contents: object, tmp_path: Path, loguru_records: list[str]
) -> None:
    """Reading it as an empty history rather than a lost one re-pops every window it named."""
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(contents))

    ledger = AutoOpenLedger(path=path)

    assert not ledger.is_delivered(ChatId("chat-1"))
    assert ledger.owed_chat_ids() == set()
    assert not ledger.is_history_known
    assert any("wrong shape" in record for record in loguru_records)
