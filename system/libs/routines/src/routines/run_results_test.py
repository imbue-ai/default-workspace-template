"""Reporting that a run's work failed: from a command run, into its result file, and from a routine's chat, for
the wake that woke it."""

from pathlib import Path

import pytest

from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from routines.data_types import ResultLink
from routines.data_types import RunResult
from routines.errors import NoRunToReportOnError
from routines.paths import RESULT_FILENAME
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.primitives import RunOutcome
from routines.run_results import read_result
from routines.run_results import report_failure
from routines.run_results import take_failure_report
from routines.state import FileStateStore

DIGEST = RoutineId("morning-digest")


def test_a_command_runs_report_keeps_what_its_result_file_already_says(
    paths: RoutinesPaths, states: FileStateStore, tmp_path: Path
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    earlier = RunResult(
        summary="Fetched 0 items",
        links=(ResultLink(label=NonEmptyStr("Note"), url=NonEmptyStr("/note")),),
        chat_id="agent-1",
    )
    (run_dir / RESULT_FILENAME).write_text(earlier.model_dump_json())

    said = report_failure(paths, states, "The feed refused the fetch.", run_dir=str(run_dir), chat_id="agent-1")

    assert read_result(run_dir / RESULT_FILENAME) == RunResult(
        summary="The feed refused the fetch.",
        links=earlier.links,
        chat_id="agent-1",
        outcome=RunOutcome.FAILED,
    )
    assert said == "This run will be recorded as failed: The feed refused the fetch."
    assert not paths.failure_report_path(DIGEST).exists()


def test_a_command_runs_report_is_cut_to_one_line_and_an_empty_one_keeps_the_summary_already_there(
    paths: RoutinesPaths, states: FileStateStore, tmp_path: Path
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / RESULT_FILENAME).write_text(RunResult(summary="Fetched 0 items").model_dump_json())

    said = report_failure(paths, states, "", run_dir=str(run_dir), chat_id="")

    assert read_result(run_dir / RESULT_FILENAME) == RunResult(summary="Fetched 0 items", outcome=RunOutcome.FAILED)
    assert said == "This run will be recorded as failed: Fetched 0 items"

    report_failure(paths, states, "\nThe feed refused the fetch.\nHTTP 403 at 07:02", run_dir=str(run_dir), chat_id="")

    assert read_result(run_dir / RESULT_FILENAME).summary == "The feed refused the fetch."


def test_an_empty_report_says_what_the_run_will_be_summarized_by_rather_than_nothing(
    paths: RoutinesPaths, states: FileStateStore, tmp_path: Path
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    states.update(DIGEST, lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "agent-1")))

    from_command = report_failure(paths, states, "", run_dir=str(run_dir), chat_id="")
    from_chat = report_failure(paths, states, "  ", run_dir="", chat_id="agent-1")

    assert from_command == "This run will be recorded as failed."
    assert from_chat == (
        "The run of morning-digest will be recorded as failed when this turn ends, with your last message as its "
        "summary."
    )
    report = take_failure_report(paths, DIGEST)
    assert report is not None and report.summary == ""


def test_a_chats_report_goes_to_the_routine_whose_chat_it_is(paths: RoutinesPaths, states: FileStateStore) -> None:
    states.update(
        RoutineId("inbox-digest"),
        lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "agent-9")),
    )
    states.update(DIGEST, lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "agent-1")))

    report_failure(paths, states, "The Gmail sign-in has expired.", run_dir="", chat_id="agent-1")

    report = take_failure_report(paths, DIGEST)
    assert report is not None and report.summary == "The Gmail sign-in has expired."
    assert take_failure_report(paths, DIGEST) is None
    assert take_failure_report(paths, RoutineId("inbox-digest")) is None


def test_a_failure_report_that_does_not_parse_is_dropped_so_it_cannot_fail_a_later_wake(paths: RoutinesPaths) -> None:
    report_path = paths.failure_report_path(DIGEST)
    report_path.parent.mkdir(parents=True)
    report_path.write_text("{not json")

    assert take_failure_report(paths, DIGEST) is None
    assert not report_path.exists()


@pytest.mark.parametrize("chat_id", ["", "agent-of-an-ordinary-chat"])
def test_a_report_from_outside_any_routine_run_or_routine_chat_is_refused(
    paths: RoutinesPaths, states: FileStateStore, chat_id: str
) -> None:
    states.update(DIGEST, lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "agent-1")))

    with pytest.raises(NoRunToReportOnError):
        report_failure(paths, states, "Something failed.", run_dir="", chat_id=chat_id)
