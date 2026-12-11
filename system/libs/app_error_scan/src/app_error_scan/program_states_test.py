"""The services part of the survey, against a stand-in for supervisord's control socket."""

from pathlib import Path

from supervisord_client.data_types import ProcessState
from supervisord_client.testing import fake_supervisord

from app_error_scan.data_types import ExpectedReason, ProgramProblem
from app_error_scan.program_states import (
    SUPERVISOR_CONF_DIR,
    read_expected_exit_codes,
    survey_programs,
)
from app_error_scan.testing import SUPERVISOR_NOW, process_info


def test_programs_not_running_are_listed_and_only_unexpected_states_are_findings(
    workspace_root: Path,
) -> None:
    programs = [
        process_info("chat", "RUNNING", start=SUPERVISOR_NOW - 9000),
        process_info(
            "env-converge",
            "EXITED",
            start=SUPERVISOR_NOW - 7300,
            stop=SUPERVISOR_NOW - 7200,
            exitstatus=3,
        ),
        process_info("screen-xorg", "STOPPED", group="screen-stack"),
        process_info(
            "budget",
            "FATAL",
            stop=SUPERVISOR_NOW - 300,
            exitstatus=1,
            spawnerr="Exited too quickly",
        ),
        process_info("indexer", "STARTING", start=SUPERVISOR_NOW - 720),
        process_info(
            "notes",
            "EXITED",
            start=SUPERVISOR_NOW - 100,
            stop=SUPERVISOR_NOW - 60,
            exitstatus=0,
        ),
        process_info(
            "budget-sync",
            "EXITED",
            start=SUPERVISOR_NOW - 100,
            stop=SUPERVISOR_NOW - 60,
            exitstatus=2,
        ),
        process_info(
            "budget-worker",
            "STOPPED",
            start=SUPERVISOR_NOW - 500,
            stop=SUPERVISOR_NOW - 400,
        ),
        # Stopping for the first time: supervisord's stop field is still 0.
        process_info("files", "STOPPING", start=SUPERVISOR_NOW - 900),
    ]
    with fake_supervisord(getAllProcessInfo=lambda: programs) as sock:
        survey = survey_programs(
            sock, read_expected_exit_codes(workspace_root / SUPERVISOR_CONF_DIR)
        )

    assert survey.program_count == 9
    assert survey.problems == (
        ProgramProblem(
            name="env-converge",
            state=ProcessState.EXITED,
            exit_status=3,
            seconds_in_state=7200,
            spawn_error="",
            expected_reason=ExpectedReason.EXPECTED_EXIT,
        ),
        ProgramProblem(
            name="screen-stack:screen-xorg",
            state=ProcessState.STOPPED,
            exit_status=0,
            seconds_in_state=None,
            spawn_error="",
            expected_reason=ExpectedReason.NEVER_STARTED,
        ),
        ProgramProblem(
            name="budget",
            state=ProcessState.FATAL,
            exit_status=1,
            seconds_in_state=300,
            spawn_error="Exited too quickly",
            expected_reason=None,
        ),
        ProgramProblem(
            name="indexer",
            state=ProcessState.STARTING,
            exit_status=0,
            seconds_in_state=720,
            spawn_error="",
            expected_reason=None,
        ),
        # A program with no exitcodes in any file is held to supervisord's default, 0.
        ProgramProblem(
            name="notes",
            state=ProcessState.EXITED,
            exit_status=0,
            seconds_in_state=60,
            spawn_error="",
            expected_reason=ExpectedReason.EXPECTED_EXIT,
        ),
        ProgramProblem(
            name="budget-sync",
            state=ProcessState.EXITED,
            exit_status=2,
            seconds_in_state=60,
            spawn_error="",
            expected_reason=None,
        ),
        ProgramProblem(
            name="budget-worker",
            state=ProcessState.STOPPED,
            exit_status=0,
            seconds_in_state=400,
            spawn_error="",
            expected_reason=ExpectedReason.STOPPED_ON_REQUEST,
        ),
        ProgramProblem(
            name="files",
            state=ProcessState.STOPPING,
            exit_status=0,
            seconds_in_state=None,
            spawn_error="",
            expected_reason=None,
        ),
    )

    # The findings are the states nothing expects.
    assert [problem.name for problem in survey.unexpected_problems] == [
        "budget",
        "indexer",
        "budget-sync",
        "files",
    ]
