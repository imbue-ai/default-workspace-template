"""The routines part of the survey, over real definition files and runs the real runner made."""

import shutil

from app_error_scan.data_types import LineKind, RunTally
from app_error_scan.routine_health import survey_routines
from app_error_scan.testing import (
    add_command_routine,
    run_routine,
    start_run_in_flight,
)
from routines.data_types import RoutineDefinition
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId, RunId
from routines.service import RoutinesService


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
    assert problem.recent_runs == RunTally(
        finished_count=2,
        succeeded_count=1,
        succeeded_with_failures_count=0,
        succeeded_without_log_count=0,
    )


def test_a_routine_that_succeeds_every_run_while_its_work_fails_is_flagged_with_the_failing_lines(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    add_command_routine(
        routines_service,
        "receipts-sync",
        "sh",
        "-c",
        'echo "checking the inbox"; echo "error: gmail token expired" >&2',
    )
    add_command_routine(
        routines_service, "daily-backup", "sh", "-c", 'echo "backed up 3 files"'
    )
    for _ in range(3):
        run_routine(routines_service, "receipts-sync")
    run_routine(routines_service, "daily-backup")

    (problem,) = survey_routines(routines_service).problems

    assert (problem.routine_id, problem.health_text) == ("receipts-sync", "Working")
    assert problem.recent_runs == RunTally(
        finished_count=3,
        succeeded_count=3,
        succeeded_with_failures_count=3,
        succeeded_without_log_count=0,
    )
    failures = problem.latest_success_failures
    assert failures is not None and problem.latest_run_id is not None
    assert failures.path == routines_paths.run_log_path(
        RoutineId("receipts-sync"), RunId(problem.latest_run_id)
    )
    assert [(group.kind, group.text) for group in failures.groups] == [
        (LineKind.ERROR, "error: gmail token expired")
    ]


def test_a_success_whose_run_was_pruned_is_counted_apart_from_the_successes_that_logged_no_failures(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    add_command_routine(
        routines_service,
        "receipts-sync",
        "sh",
        "-c",
        'echo "error: gmail token expired"',
    )
    for _ in range(3):
        run_routine(routines_service, "receipts-sync")
    oldest = routines_service.runs(RoutineId("receipts-sync"))[-1]
    shutil.rmtree(routines_paths.run_dir(RoutineId("receipts-sync"), oldest.run_id))

    (problem,) = survey_routines(routines_service).problems

    assert problem.recent_runs == RunTally(
        finished_count=3,
        succeeded_count=3,
        succeeded_with_failures_count=2,
        succeeded_without_log_count=1,
    )


def test_a_finished_runs_last_line_counts_without_a_trailing_newline(
    routines_service: RoutinesService,
) -> None:
    add_command_routine(
        routines_service,
        "receipts-sync",
        "sh",
        "-c",
        "printf 'synced 0 receipts\\nerror: gmail token expired'",
    )
    run_routine(routines_service, "receipts-sync")

    (problem,) = survey_routines(routines_service).problems

    assert problem.latest_success_failures is not None
    assert [group.text for group in problem.latest_success_failures.groups] == [
        "error: gmail token expired"
    ]


def test_a_routine_that_will_not_run_again_is_not_flagged_for_the_failures_its_last_run_logged(
    routines_service: RoutinesService,
) -> None:
    add_command_routine(
        routines_service,
        "receipts-sync",
        "sh",
        "-c",
        'echo "error: gmail token expired"',
    )
    routines_service.add(
        RoutineId("move-old-receipts"),
        RoutineDefinition.model_validate(
            {
                "title": "Move old receipts",
                "what": "Moves last year's receipts once.",
                "once": "2026-11-03T15:00",
                "command": ["sh", "-c", 'echo "skipped 2 receipts"'],
            }
        ),
    )
    run_routine(routines_service, "receipts-sync")
    run_routine(routines_service, "move-old-receipts")
    routines_service.set_enabled(RoutineId("receipts-sync"), False)

    assert survey_routines(routines_service).problems == ()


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
    start_run_in_flight(routines_service, "inbox-digest", is_blocked=False)

    (problem,) = survey_routines(routines_service).problems

    assert (problem.latest_run_id, problem.is_latest_run_finished) == (
        str(finished.run_id),
        True,
    )
    assert problem.latest_run_log_lines == ("token expired",)


def test_a_run_waiting_on_the_user_is_shown_over_the_last_finished_one(
    routines_service: RoutinesService, routines_paths: RoutinesPaths
) -> None:
    add_command_routine(
        routines_service, "inbox-digest", "sh", "-c", 'echo "read 3 messages"'
    )
    run_routine(routines_service, "inbox-digest")
    waiting = start_run_in_flight(routines_service, "inbox-digest", is_blocked=True)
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
