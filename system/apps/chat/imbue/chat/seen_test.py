from pathlib import Path

from workspace_layout.primitives import OWNER_PARTICIPANT_KEY
from workspace_layout.primitives import ParticipantKey

from imbue.chat.primitives import ChatId
from imbue.chat.seen import SeenStore
from imbue.chat.seen import Viewer

_CHAT = ChatId("agent-1")
_OWNER_ACCOUNT = ParticipantKey("user:user-josh-0001")
# The owner on a shared workspace: their pages ask under their account, and what they saw before sharing is under
# the synthetic owner key.
_OWNER = Viewer(key=_OWNER_ACCOUNT, read_keys=(_OWNER_ACCOUNT, OWNER_PARTICIPANT_KEY), is_owner=True)


def test_the_owners_seeing_is_read_under_both_their_keys_from_the_earliest_baseline(tmp_path: Path) -> None:
    """What the owner saw under the synthetic key before sharing, and the baseline it started then, still count once
    their pages ask under their account; what they see under the account counts under the synthetic key too."""
    store = SeenStore(root=tmp_path, clock=lambda: 100.0)
    store.know(OWNER_PARTICIPANT_KEY)
    unshared_owner = Viewer(key=OWNER_PARTICIPANT_KEY, read_keys=(OWNER_PARTICIPANT_KEY,), is_owner=True)
    assert store.note_seen(unshared_owner, _CHAT, 150.0)

    later = SeenStore(root=tmp_path, clock=lambda: 500.0)
    later.know(_OWNER_ACCOUNT)
    assert later.unseen_chat_ids(_OWNER, {_CHAT: 150.0, ChatId("agent-2"): 200.0}) == (ChatId("agent-2"),)
    assert not later.note_seen(_OWNER, _CHAT, 150.0)
    assert later.note_seen(_OWNER, _CHAT, 300.0)
    anonymous_owner = Viewer(
        key=OWNER_PARTICIPANT_KEY, read_keys=(OWNER_PARTICIPANT_KEY, _OWNER_ACCOUNT), is_owner=True
    )
    assert later.unseen_chat_ids(anonymous_owner, {_CHAT: 300.0}) == ()
    assert later.unseen_chat_ids(anonymous_owner, {_CHAT: 301.0}) == (_CHAT,)


def test_an_unreadable_record_is_ignored_and_the_person_starts_again(tmp_path: Path) -> None:
    (tmp_path / "owner.json").write_text("not json", encoding="utf-8")
    (tmp_path / "user:user-bob-4471.json").write_text('{"version": 9, "since": 0, "seen_at_by_chat_id": {}}')
    store = SeenStore(root=tmp_path, clock=lambda: 100.0)
    visitor = Viewer(
        key=ParticipantKey("user:user-bob-4471"), read_keys=(ParticipantKey("user:user-bob-4471"),), is_owner=False
    )

    assert store.unseen_chat_ids(visitor, {_CHAT: 50.0}) == ()
    store.know(visitor.key)
    assert store.unseen_chat_ids(visitor, {_CHAT: 50.0}) == ()
    assert store.unseen_chat_ids(visitor, {_CHAT: 150.0}) == (_CHAT,)
