import json
from pathlib import Path
from typing import Any

import pytest
from workspace_themes.workspace_color import WorkspaceColorRecord

from imbue.system_interface.shell.workspace_color import WorkspaceColorKeeper
from imbue.system_interface.shell.workspace_color import color_label_of
from imbue.system_interface.shell.workspace_color import host_directory_of
from imbue.system_interface.shell.workspace_color import read_agent_records


def _primary(color: str | None) -> dict[str, Any]:
    labels = {"is_primary": "true"}
    if color is not None:
        labels["color"] = color
    return {"labels": labels}


def test_the_colour_is_the_primary_agent_s_label_normalized() -> None:
    assert color_label_of([{"labels": {"color": "#111111"}}, _primary("#0B292B")]) == "#0b292b"
    assert color_label_of([_primary("teal")]) is None
    assert color_label_of([_primary(None)]) is None
    assert color_label_of([]) is None
    assert color_label_of({"not": "a list"}) is None


def test_the_records_are_read_from_the_host_directory(tmp_path: Path) -> None:
    assert host_directory_of({}) is None
    assert host_directory_of({"MNGR_HOST_DIR": str(tmp_path)}) == tmp_path
    assert read_agent_records(None) == []
    assert read_agent_records(tmp_path) == []

    for agent_id, record in (("agent-a", {"labels": {}}), ("agent-b", _primary("#3c3d06"))):
        path = tmp_path / "agents" / agent_id / "data.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(record), encoding="utf-8")
    assert color_label_of(read_agent_records(tmp_path)) == "#3c3d06"

    (tmp_path / "agents" / "agent-a" / "data.json").write_text("{half", encoding="utf-8")
    with pytest.raises(ValueError):
        read_agent_records(tmp_path)


class _Listing:
    """Answers each read of the agent records with the next of ``answers``: an exception is raised, and a callable is
    called for the records, so a test can have something happen while the read runs."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)

    def __call__(self) -> Any:
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer


def _records_a_pick_overtook(keeper: WorkspaceColorKeeper, pick: str, records: Any) -> Any:
    """What a read of the agent records answers when ``pick`` was announced while it ran: ``records``, as they stood
    when the read began."""
    keeper.refresh_until(pick)
    return records


def _records_a_refresh_read_too(keeper: WorkspaceColorKeeper, records: Any) -> Any:
    """What a read of the agent records answers when a plain refresh read them while it ran: ``records``, after the
    refresh took the answer that follows this one."""
    keeper.refresh()
    return records


def test_a_changed_label_is_kept_and_announced_once(tmp_path: Path) -> None:
    announced: list[str] = []
    keeper = WorkspaceColorKeeper(
        state_path=tmp_path / "workspace_color.json",
        on_changed=lambda: announced.append("changed"),
        list_agents=_Listing([_primary("#3c3d06")], [_primary("#3c3d06")], OSError("unreadable"), []),
    )

    keeper.refresh()
    keeper.refresh()
    assert keeper.read() == WorkspaceColorRecord(hex="#3c3d06")
    assert announced == ["changed"]

    keeper.refresh()
    assert keeper.read() == WorkspaceColorRecord(hex="#3c3d06")

    keeper.refresh()
    assert keeper.read() == WorkspaceColorRecord(hex=None)
    assert announced == ["changed", "changed"]


def test_an_announced_pick_is_worn_at_once_and_kept_once_the_label_says_it(tmp_path: Path) -> None:
    announced: list[str | None] = []
    keeper = WorkspaceColorKeeper(
        state_path=tmp_path / "workspace_color.json",
        on_changed=lambda: announced.append(keeper.read().hex),
        list_agents=_Listing([_primary("#492222")], [_primary("#9fbbd3")]),
        reread_interval_seconds=0.001,
        reread_window_seconds=1.0,
    )

    keeper.refresh_until("#9FBBD3")

    assert announced == ["#9fbbd3"]
    assert keeper.read() == WorkspaceColorRecord(hex="#9fbbd3")


def test_a_pick_the_label_never_comes_to_say_gives_way_to_the_label(tmp_path: Path) -> None:
    announced: list[str | None] = []
    keeper = WorkspaceColorKeeper(
        state_path=tmp_path / "workspace_color.json",
        on_changed=lambda: announced.append(keeper.read().hex),
        list_agents=_Listing(*([[_primary("#492222")]] * 4)),
        reread_interval_seconds=0.001,
        reread_window_seconds=0.004,
    )

    keeper.refresh_until("#9fbbd3")

    assert announced == ["#9fbbd3", "#492222"]
    assert keeper.read() == WorkspaceColorRecord(hex="#492222")


@pytest.mark.parametrize(
    ("earlier_pick", "expected_announcements"),
    [
        pytest.param(None, ["#9fbbd3"], id="by-a-plain-refresh"),
        pytest.param("#492222", ["#492222", "#9fbbd3"], id="by-an-earlier-pick-s-reread"),
    ],
)
def test_a_label_read_before_a_pick_was_announced_does_not_replace_the_pick(
    tmp_path: Path, earlier_pick: str | None, expected_announcements: list[str]
) -> None:
    announced: list[str | None] = []
    keeper = WorkspaceColorKeeper(
        state_path=tmp_path / "workspace_color.json",
        on_changed=lambda: announced.append(keeper.read().hex),
        # The first read began before the pick was announced and answers the label the earlier pick, if there is one,
        # waited for; the second is the pick's own, by when the label says the pick.
        list_agents=_Listing(
            lambda: _records_a_pick_overtook(keeper, "#9fbbd3", [_primary("#492222")]), [_primary("#9fbbd3")]
        ),
        reread_interval_seconds=0.001,
        reread_window_seconds=1.0,
    )

    keeper.refresh_until(earlier_pick)

    assert announced == expected_announcements
    assert keeper.read() == WorkspaceColorRecord(hex="#9fbbd3")


def test_a_pick_a_label_read_replaced_while_it_waited_is_worn_again_once_the_label_says_it(tmp_path: Path) -> None:
    announced: list[str | None] = []
    old_label = [_primary("#492222")]
    keeper = WorkspaceColorKeeper(
        state_path=tmp_path / "workspace_color.json",
        on_changed=lambda: announced.append(keeper.read().hex),
        # The pick's first reread and the refresh made during it both read the label before it says the pick.
        list_agents=_Listing(lambda: _records_a_refresh_read_too(keeper, old_label), old_label, [_primary("#9fbbd3")]),
        reread_interval_seconds=0.001,
        reread_window_seconds=1.0,
    )

    keeper.refresh_until("#9fbbd3")

    assert announced == ["#9fbbd3", "#492222", "#9fbbd3"]
    assert keeper.read() == WorkspaceColorRecord(hex="#9fbbd3")
