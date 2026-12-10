"""The routines part of the survey, over real definition files and runs the real runner made."""

import os

from imbue.imbue_common.model_update import to_update

from check_app_errors_skill.routine_health import survey_routines
from check_app_errors_skill.testing import add_command_routine, run_routine
from routines.data_types import CurrentRun
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId, RunId, RunTrigger
from routines.service import RoutinesService
from routines.testing import TEST_NOW


def test_a_failing_routine_that_never_worked_is_flagged_with_its_latest_run_log(
    routines_service: RoutinesService,
) -> None:
    add_command_routine(routines_service, "daily-backup", "sh", "-c", "true")
    add_command_routine(
        routines_service,
        "inbox-digest",
        "sh",
        "-c",
        'echo "reading the inbox"; echo "gws: command not found" >&2; exit 127',
    )
    run_routine(routines_service, "daily-backup")
    run_routine(routines_service, "inbox-digest")

    survey = survey_routines(routines_service)

    assert survey.routine_count == 2
    (problem,) = survey.problems
    assert (problem.routine_id, problem.health_text, problem.is_never_worked) == (
        "inbox-digest",
        "Failing",
        True,
    )
    assert problem.health_detail == "Never worked yet; 1 failed try."
    assert problem.latest_run_id is not None
    assert problem.latest_run_log_lines == (
        "reading the inbox",
        "gws: command not found",
    )


def test_a_routine_that_worked_before_failing_is_not_called_never_worked(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    add_command_routine(
        routines_service, "news-sync", "sh", "-c", "test ! -e stop-here"
    )
    run_routine(routines_service, "news-sync")
    (routines_paths.repo_root / "stop-here").touch()
    run_routine(routines_service, "news-sync")

    (problem,) = survey_routines(routines_service).problems

    assert (problem.health_text, problem.is_never_worked) == ("Failing", False)


def test_a_broken_definition_is_listed_with_why_and_no_run(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    (routines_paths.definitions_dir / "half-written.toml").write_text(
        'title = "Half written"\n'
    )

    (problem,) = survey_routines(routines_service).problems

    assert (problem.routine_id, problem.health_text, problem.latest_run_id) == (
        "half-written",
        "Broken",
        None,
    )
    assert problem.health_detail
    assert problem.is_never_worked is False


def test_the_log_shown_is_the_last_finished_runs_while_a_retry_is_going(
    routines_service: RoutinesService,
) -> None:
    add_command_routine(
        routines_service, "inbox-digest", "sh", "-c", 'echo "token expired"; exit 1'
    )
    run_routine(routines_service, "inbox-digest")
    finished = routines_service.states.read(RoutineId("inbox-digest")).last_run
    assert finished is not None
    retry = CurrentRun(
        run_id=RunId.generate(),
        pid=os.getpid(),
        trigger=RunTrigger.MANUAL,
        started_at=TEST_NOW,
    )
    routines_service.states.update(
        RoutineId("inbox-digest"),
        lambda state: state.model_copy_update(
            to_update(state.field_ref().current_run, retry)
        ),
    )

    (problem,) = survey_routines(routines_service).problems

    assert (problem.latest_run_id, problem.is_latest_run_finished) == (
        str(finished.run_id),
        True,
    )
    assert problem.latest_run_log_lines == ("token expired",)


def test_a_first_run_waiting_on_the_user_is_shown_as_the_run_in_flight(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    add_command_routine(routines_service, "inbox-digest", "sh", "-c", "true")
    waiting = CurrentRun(
        run_id=RunId.generate(),
        pid=os.getpid(),
        trigger=RunTrigger.MANUAL,
        started_at=TEST_NOW,
        is_blocked=True,
    )
    routines_service.states.update(
        RoutineId("inbox-digest"),
        lambda state: state.model_copy_update(
            to_update(state.field_ref().current_run, waiting)
        ),
    )
    run_log = routines_paths.run_log_path(RoutineId("inbox-digest"), waiting.run_id)
    run_log.parent.mkdir(parents=True)
    run_log.write_text("asked which inbox to read\n")

    (problem,) = survey_routines(routines_service).problems

    assert (problem.health_text, problem.latest_run_id) == (
        "Needs you",
        str(waiting.run_id),
    )
    assert problem.is_latest_run_finished is False
    assert problem.latest_run_log_lines == ("asked which inbox to read",)
