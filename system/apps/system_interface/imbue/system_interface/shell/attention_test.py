from datetime import datetime
from datetime import timezone
from pathlib import Path

from workspace_layout.primitives import ClientId
from workspace_layout.primitives import WindowId

from imbue.system_interface.shell.attention import AttentionWindowStore

_WIN_1 = WindowId("win-0000000000000001")
_WIN_2 = WindowId("win-0000000000000002")
_WIN_3 = WindowId("win-0000000000000003")
_CLIENT = ClientId("c1")
_OTHER_CLIENT = ClientId("c2")
_SHOWN_AT = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def test_a_show_drops_the_clients_holds_on_windows_since_gone_and_leaves_other_clients_alone(tmp_path: Path) -> None:
    store = AttentionWindowStore(state_directory=tmp_path)
    every_window = frozenset({_WIN_1, _WIN_2, _WIN_3})
    store.note_shown(_CLIENT, _WIN_1, _SHOWN_AT, lambda: every_window)
    store.note_shown(_CLIENT, _WIN_2, _SHOWN_AT, lambda: every_window)
    store.note_shown(_OTHER_CLIENT, _WIN_1, _SHOWN_AT, lambda: every_window)

    store.note_shown(_CLIENT, _WIN_3, _SHOWN_AT, lambda: frozenset({_WIN_2, _WIN_3}))

    assert store.unattended_window_ids(_CLIENT) == {_WIN_2, _WIN_3}
    assert store.unattended_window_ids(_OTHER_CLIENT) == {_WIN_1}


def test_a_pruned_clients_holds_go_with_it(tmp_path: Path) -> None:
    store = AttentionWindowStore(state_directory=tmp_path)
    assert store.forget_client(_CLIENT) is False
    store.note_shown(_CLIENT, _WIN_1, _SHOWN_AT, lambda: frozenset({_WIN_1}))
    store.note_shown(_OTHER_CLIENT, _WIN_1, _SHOWN_AT, lambda: frozenset({_WIN_1}))

    assert store.forget_client(_CLIENT) is True

    assert store.unattended_window_ids(_CLIENT) == frozenset()
    assert store.unattended_window_ids(_OTHER_CLIENT) == {_WIN_1}
