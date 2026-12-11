import os
import threading
from pathlib import Path

import pytest

from caretaker.errors import CaretakerStateError
from caretaker.state import CaretakerState
from caretaker.state import CaretakerStateStore
from caretaker.state import PassRecord
from caretaker.state import PassStatus
from caretaker.testing import TEST_NOW
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr


def _consent(state: CaretakerState) -> CaretakerState:
    return state.model_copy_update(to_update(state.field_ref().consent, True))


def test_a_write_that_was_interrupted_leaves_the_stored_state_as_it_was(tmp_path: Path) -> None:
    store = CaretakerStateStore(repo_root=tmp_path)
    store.update(_consent)
    stored = store.state_path.read_text()
    # What a writer killed mid-write leaves behind: part of a state, in the scratch file it was writing.
    (store.directory / f"{store.state_path.name}.99999.tmp").write_text(stored[: len(stored) // 2])

    assert store.read().consent is True

    # A write that cannot finish (its scratch path is taken by a directory) changes nothing either.
    blocked = CaretakerStateStore(repo_root=tmp_path / "elsewhere")
    blocked.update(_consent)
    (blocked.directory / f"{blocked.state_path.name}.{os.getpid()}.tmp").mkdir()
    with pytest.raises(CaretakerStateError, match="cannot write"):
        blocked.update(lambda state: state.model_copy_update(to_update(state.field_ref().consent, False)))
    assert blocked.read().consent is True


def test_a_file_that_is_not_a_state_is_refused_rather_than_read_as_a_fresh_one(tmp_path: Path) -> None:
    # Reading it as fresh would forget the user's answer and introduce the Caretaker all over again.
    store = CaretakerStateStore(repo_root=tmp_path)
    store.directory.mkdir(parents=True)
    store.state_path.write_text('{"consent": tr')

    with pytest.raises(CaretakerStateError, match="does not hold"):
        store.read()
    with pytest.raises(CaretakerStateError):
        store.update(_consent)
    assert store.state_path.read_text() == '{"consent": tr'


def test_writers_at_once_each_keep_what_the_others_stored(tmp_path: Path) -> None:
    store = CaretakerStateStore(repo_root=tmp_path)
    slugs = [f"pass-{index}" for index in range(12)]

    def record_pass(slug: str) -> None:
        record = PassRecord(
            slug=NonEmptyStr(slug),
            creations=(NonEmptyStr(f"app:{slug}"),),
            worker_name=NonEmptyStr(f"update-{slug}"),
            status=PassStatus.IN_FLIGHT,
            started_at=TEST_NOW,
        )
        store.update(
            lambda state: state.model_copy_update(to_update(state.field_ref().passes, (*state.passes, record)))
        )

    threads = [threading.Thread(target=record_pass, args=(slug,)) for slug in slugs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(record.slug for record in store.read().passes) == sorted(slugs)
