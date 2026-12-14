"""Tests for the workspace's tour record."""

import json
import os
import re
import time
from pathlib import Path

import pytest
from onboarding_activity.markers import MARKER_DIR_ENV
from onboarding_activity.markers import Marker
from onboarding_activity.markers import is_marked
from onboarding_activity.markers import marked_at

from imbue.system_interface.shell.tour import OFFER_TOUR_FILENAME
from imbue.system_interface.shell.tour import TOUR_FILENAME
from imbue.system_interface.shell.tour import TourProgress
from imbue.system_interface.shell.tour import TourStore
from imbue.system_interface.shell.tour import UNOFFERED_TOUR
from imbue.system_interface.shell.tour import UNSEEN_TOUR


def test_a_new_workspaces_tour_record_defaults_to_unseen_and_round_trips(tmp_path: Path) -> None:
    (tmp_path / OFFER_TOUR_FILENAME).touch()
    store = TourStore(state_directory=tmp_path)
    assert store.read() == UNSEEN_TOUR
    store.write(TourProgress(is_seen=True, resume_card_id="connect"))
    assert store.read() == TourProgress(is_seen=True, resume_card_id="connect")
    assert json.loads((tmp_path / TOUR_FILENAME).read_text()) == {
        "version": 1,
        "is_seen": True,
        "resume_card_id": "connect",
        "is_finished": False,
        "is_checklist_offered": True,
    }
    store.write(TourProgress(is_seen=True, resume_card_id=None))
    assert store.read() == TourProgress(is_seen=True, resume_card_id=None)


def test_a_record_written_before_the_resume_card_reads_with_nothing_to_resume(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True}))
    assert store.read() == TourProgress(is_seen=True, resume_card_id=None)


@pytest.mark.parametrize(
    ("resume_index", "resume_card_id"),
    [
        # The opening card was folded into the agent card.
        (0, "agent"),
        (1, "agent"),
        # The chat window's and the apps' cards, since dropped, resume at the card that now follows the workspace card,
        # which those tours had not reached; a card the tour still has resumes at itself.
        (3, "providers"),
        (4, "providers"),
        (5, "connect"),
        (10, "providers"),
        # The card about durable work, dropped too, was the last before the closing card.
        (11, "done"),
        (12, "done"),
        (13, None),
        (None, None),
    ],
)
def test_a_record_that_says_where_to_resume_by_position_resumes_at_the_card_that_position_held(
    tmp_path: Path, resume_index: int | None, resume_card_id: str | None
) -> None:
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_index": resume_index}))

    assert store.read() == TourProgress(is_seen=True, resume_card_id=resume_card_id)


@pytest.mark.frontend
def test_every_position_an_older_record_holds_resumes_at_a_card_the_page_has(tmp_path: Path) -> None:
    """The positions an older record holds map to card ids here, while the cards are the page's (``tourCards.ts``);
    a card renamed or dropped there and not here would leave such a tour nothing to resume at."""
    tour_cards_ts = Path(__file__).parents[3] / "frontend" / "src" / "model" / "tourCards.ts"
    card_ids = set(re.findall(r'\bid: "([^"]+)"', tour_cards_ts.read_text()))
    assert card_ids, f"no card ids found in {tour_cards_ts}"
    store = TourStore(state_directory=tmp_path)
    resumed_card_ids: set[str | None] = set()
    for resume_index in range(13):
        (tmp_path / TOUR_FILENAME).write_text(
            json.dumps({"version": 1, "is_seen": True, "resume_index": resume_index})
        )
        resumed_card_ids.add(store.read().resume_card_id)

    assert resumed_card_ids <= card_ids, resumed_card_ids - card_ids


def test_a_record_that_names_its_card_resumes_there_whatever_position_it_also_holds(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(
        json.dumps({"version": 1, "is_seen": True, "resume_card_id": "share", "resume_index": 0})
    )

    assert store.read() == TourProgress(is_seen=True, resume_card_id="share")
    store.write(store.read())
    assert "resume_index" not in json.loads((tmp_path / TOUR_FILENAME).read_text())


def test_a_record_that_names_a_card_dropped_since_resumes_at_the_card_that_followed_it(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_card_id": "durable"}))

    assert store.read() == TourProgress(is_seen=True, resume_card_id="done")


def test_a_workspace_not_marked_new_reads_as_having_seen_the_tour_unless_a_record_says_otherwise(
    tmp_path: Path,
) -> None:
    store = TourStore(state_directory=tmp_path)
    assert store.read() == UNOFFERED_TOUR
    (tmp_path / TOUR_FILENAME).write_text("{not json")
    assert store.read() == UNOFFERED_TOUR
    # A stored record wins over the default, even one that asks for the checklist and the tour again.
    store.write(UNSEEN_TOUR)
    assert store.read() == UNSEEN_TOUR


def test_an_unreadable_or_foreign_tour_record_reads_as_unseen_in_a_new_workspace(tmp_path: Path) -> None:
    (tmp_path / OFFER_TOUR_FILENAME).touch()
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text("{not json")
    assert store.read() == UNSEEN_TOUR
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 2, "is_seen": True}))
    assert store.read() == UNSEEN_TOUR
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": "not a flag"}))
    assert store.read() == UNSEEN_TOUR
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_index": -1}))
    assert store.read() == UNSEEN_TOUR
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_card_id": ""}))
    assert store.read() == UNSEEN_TOUR


def test_a_new_workspace_has_the_checklist_still_to_offer_and_records_that_it_was(tmp_path: Path) -> None:
    (tmp_path / OFFER_TOUR_FILENAME).touch()
    store = TourStore(state_directory=tmp_path)
    assert not store.read().is_checklist_offered

    store.write(TourProgress(is_seen=False, resume_card_id=None, is_checklist_offered=True))

    assert store.read() == TourProgress(is_seen=False, resume_card_id=None, is_checklist_offered=True)
    assert json.loads((tmp_path / TOUR_FILENAME).read_text())["is_checklist_offered"] is True


def test_a_record_written_before_the_checklist_flag_reads_as_offered(tmp_path: Path) -> None:
    (tmp_path / OFFER_TOUR_FILENAME).touch()
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_card_id": "intro"}))

    assert store.read().is_checklist_offered
    assert UNOFFERED_TOUR.is_checklist_offered


def test_a_record_written_before_the_finished_flag_reads_as_not_finished(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)
    (tmp_path / TOUR_FILENAME).write_text(json.dumps({"version": 1, "is_seen": True, "resume_card_id": None}))
    assert store.read() == TourProgress(is_seen=True, resume_card_id=None, is_finished=False)
    assert not UNSEEN_TOUR.is_finished and not UNOFFERED_TOUR.is_finished


def test_a_finished_record_round_trips_and_sets_the_marker_on_every_such_write(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)

    store.write(TourProgress(is_seen=True, resume_card_id="workspace"))
    store.write(TourProgress(is_seen=True, resume_card_id=None))

    # Seen, and even seen with nothing to resume, is not finished until the page says so.
    assert not is_marked(Marker.TOUR_FINISHED)

    store.write(TourProgress(is_seen=True, resume_card_id=None, is_finished=True))

    assert store.read() == TourProgress(is_seen=True, resume_card_id=None, is_finished=True)
    assert json.loads((tmp_path / TOUR_FILENAME).read_text())["is_finished"] is True
    assert is_marked(Marker.TOUR_FINISHED)
    long_ago = time.time() - 3600
    os.utime(Path(os.environ[MARKER_DIR_ENV]) / Marker.TOUR_FINISHED.value, (long_ago, long_ago))

    store.write(TourProgress(is_seen=True, resume_card_id=None, is_finished=True))

    marked_again_at = marked_at(Marker.TOUR_FINISHED)
    assert marked_again_at is not None and marked_again_at.timestamp() > long_ago + 1800


def test_the_marker_outlives_a_record_that_asks_for_the_tour_again(tmp_path: Path) -> None:
    store = TourStore(state_directory=tmp_path)
    store.write(TourProgress(is_seen=True, resume_card_id=None, is_finished=True))

    store.write(UNSEEN_TOUR)

    assert store.read() == UNSEEN_TOUR
    assert is_marked(Marker.TOUR_FINISHED)


def test_a_marker_that_cannot_be_written_does_not_fail_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A file where the marker directory should be: nothing can be made under it.
    blocked = tmp_path / "blocked"
    blocked.write_text("")
    monkeypatch.setenv(MARKER_DIR_ENV, str(blocked))
    store = TourStore(state_directory=tmp_path / "state")

    store.write(TourProgress(is_seen=True, resume_card_id=None, is_finished=True))

    assert store.read() == TourProgress(is_seen=True, resume_card_id=None, is_finished=True)
