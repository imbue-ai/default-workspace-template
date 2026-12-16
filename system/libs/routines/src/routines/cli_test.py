import json
import subprocess
from datetime import timedelta
from pathlib import Path

from click.testing import CliRunner
from click.testing import Result

from imbue.imbue_common.model_update import to_update
from routines.cli import DEFAULT_WAKE_TIMEOUT
from routines.cli import LEAST_WAKE_WAIT
from routines.cli import WAKE_MARGIN_BEFORE_RUN_DEADLINE
from routines.cli import routines
from routines.cli import run_routine_of
from routines.cli import wait_within_run
from routines.cli import wake_defaults
from routines.cli import wake_run_result
from routines.data_types import CurrentRun
from routines.data_types import RoutineDefinition
from routines.data_types import RunResult
from routines.data_types import WakeOutcome
from routines.migrate import LEGACY_ENV_WRAPPER_PATH
from routines.migrate import LIVE_CRON_DIR_ENV
from routines.mock_http_server_test import FakeHttpServer
from routines.paths import REPO_ROOT_ENV
from routines.paths import RESULT_FILENAME
from routines.paths import RoutinesPaths
from routines.primitives import RoutineId
from routines.primitives import RunId
from routines.primitives import RunOutcome
from routines.primitives import RunTrigger
from routines.primitives import RunWarning
from routines.run_results import take_failure_report
from routines.runner import ROUTINE_ID_ENV
from routines.runner import RUN_DIR_ENV
from routines.runner import RUN_ID_ENV
from routines.state import FileStateStore
from routines.testing import TEST_NOW
from routines.testing import legacy_runner_line
from routines.testing import make_user_app
from routines.testing import wait_for_last_run
from routines.testing import write_app_definition

_APP_ROUTINE_TOML = 'title = "Inbox status"\nwhat = "Checks mail."\nevery = "1d"\nat = "07:30"\ncommand = ["true"]\n'


def _commit_subjects(paths: RoutinesPaths) -> list[str]:
    """Every commit of the workspace, newest first."""
    log = subprocess.run(
        ["git", "log", "--format=%s"], cwd=paths.repo_root, capture_output=True, text=True, check=True
    )
    return log.stdout.splitlines()


DIGEST_RECURRENCES_PATH = "/api/recurring-chats/routine:digest/recurrences"
STARTED_ON_C1: dict[str, object] = {
    "outcome": "started",
    "chat_id": "c1",
    "agent_id": "agent-next",
    "recurrence": 42,
    "recurrence_id": "recurrence-agent-next",
    "is_chat_created": False,
    "is_busy_replaced": False,
    "opening_event_id": "c1:switch:41",
    "name": "digest",
    "display_name": "Digest",
}


def _invoke(paths: RoutinesPaths, *args: str, environ: dict[str, str] | None = None) -> Result:
    runner = CliRunner()
    env = {REPO_ROOT_ENV: str(paths.repo_root), **(environ or {})}
    return runner.invoke(routines, list(args), env=env, catch_exceptions=False)


def _add_command_routine(paths: RoutinesPaths, *command: str, every: str = "1h", **flags: str) -> Result:
    """``routines add x`` with a placeholder title and sentence, the cadence, any other flag, and the command."""
    flag_args = [arg for name, value in flags.items() for arg in (f"--{name.replace('_', '-')}", value)]
    return _invoke(paths, "add", "x", "--title", "X", "--what", "Y", "--every", every, *flag_args, "--", *command)


def test_add_list_show_edit_and_remove_round_trip(git_paths: RoutinesPaths) -> None:
    added = _invoke(
        git_paths,
        "add",
        "news-sync",
        "--title",
        "News sync",
        "--what",
        "Pulls news.",
        "--every",
        "6h",
        "--",
        "python3",
        "sync.py",
    )
    assert added.exit_code == 0, added.output
    assert (git_paths.definitions_dir / "news-sync.toml").is_file()
    assert (
        subprocess.run(
            ["git", "log", "--format=%s", "-1"], cwd=git_paths.repo_root, capture_output=True, text=True
        ).stdout.strip()
        == "routines: add news-sync"
    )

    listed = _invoke(git_paths, "list", "--format", "json")
    listing = json.loads(listed.output)
    assert [row["routine_id"] for row in listing["routines"]] == ["news-sync"]
    assert listing["routines"][0]["health"] == "NOT_RUN_YET"
    assert listing["routines"][0]["schedule_text"] == "Every 6 hours"

    shown = _invoke(git_paths, "show", "news-sync")
    assert "News sync (news-sync)" in shown.output
    assert "Every 6 hours" in shown.output

    edited = _invoke(git_paths, "edit", "news-sync", "--every", "1d", "--at", "07:30", "--days", "mon,fri")
    assert edited.exit_code == 0, edited.output
    assert "Every Monday and Friday at 7:30 am" in _invoke(git_paths, "show", "news-sync").output

    # The kept time of day refuses a cadence under a day; an empty value clears it.
    kept = _invoke(git_paths, "edit", "news-sync", "--every", "2h")
    assert kept.exit_code == 1
    assert "a day or longer" in kept.output
    cleared = _invoke(git_paths, "edit", "news-sync", "--every", "2h", "--at", "", "--days", "")
    assert cleared.exit_code == 0, cleared.output
    assert "Every 2 hours" in _invoke(git_paths, "show", "news-sync").output

    removed = _invoke(git_paths, "remove", "news-sync")
    assert removed.exit_code == 0
    assert not (git_paths.definitions_dir / "news-sync.toml").exists()
    assert "No routines yet" in _invoke(git_paths, "list").output


def test_add_for_a_user_app_writes_the_definition_into_the_apps_directory_and_commits_it(
    git_paths: RoutinesPaths,
) -> None:
    make_user_app(git_paths, "inbox-status")

    added = _add_command_routine(git_paths, "true", app="inbox-status")

    path = git_paths.repo_root / "system/apps/inbox_status/routines/x.toml"
    assert added.exit_code == 0, added.output
    assert added.output == f"Added x at {path}\n"
    assert 'app = "inbox-status"' in path.read_text()
    assert not (git_paths.definitions_dir / "x.toml").exists()
    committed = subprocess.run(
        ["git", "log", "--format=%s", "--name-only", "-1"],
        cwd=git_paths.repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert committed.stdout.split() == ["routines:", "add", "x", "system/apps/inbox_status/routines/x.toml"]
    assert f"file:     {path}" in _invoke(git_paths, "show", "x").output


def test_add_for_an_app_that_is_no_user_app_writes_the_definition_under_system_routines(
    git_paths: RoutinesPaths,
) -> None:
    """A built-in app has its directory under system/apps and no record of an install."""
    git_paths.app_dir("chat").mkdir(parents=True)

    added = _add_command_routine(git_paths, "true", app="chat")

    assert added.exit_code == 0, added.output
    assert (git_paths.definitions_dir / "x.toml").is_file()
    assert not git_paths.app_definitions_dir("chat").exists()


def test_edit_reschedules_a_routine_an_app_owns_without_touching_its_file_or_committing(
    git_paths: RoutinesPaths,
) -> None:
    path = write_app_definition(git_paths, "inbox_status", RoutineId("inbox-status"), _APP_ROUTINE_TOML)
    commits_before = _commit_subjects(git_paths)

    edited = _invoke(git_paths, "edit", "inbox-status", "--every", "1w", "--days", "mon")

    assert edited.exit_code == 0, edited.output
    assert edited.output == f"Updated inbox-status at {git_paths.state_path(RoutineId('inbox-status'))}\n"
    # The flags go over the routine as it runs: the next one keeps the weekly cadence the first one set.
    assert _invoke(git_paths, "edit", "inbox-status", "--at", "09:00").exit_code == 0
    assert "Every week on Monday at 9:00 am" in _invoke(git_paths, "show", "inbox-status").output
    assert path.read_text() == _APP_ROUTINE_TOML
    assert _commit_subjects(git_paths) == commits_before


def test_edit_of_a_routine_with_no_definition_it_may_rewrite_says_why_rather_than_asking_for_every_field(
    git_paths: RoutinesPaths,
) -> None:
    # An id two files share, and an app's file that does not parse: neither has a definition to edit.
    write_app_definition(git_paths, "inbox_status", RoutineId("inbox-status"), _APP_ROUTINE_TOML)
    git_paths.workspace_definition_path(RoutineId("inbox-status")).parent.mkdir(parents=True, exist_ok=True)
    git_paths.workspace_definition_path(RoutineId("inbox-status")).write_text(_APP_ROUTINE_TOML)
    write_app_definition(git_paths, "inbox_status", RoutineId("mail-check"), "title = [not toml")

    duplicated = _invoke(git_paths, "edit", "inbox-status", "--every", "2h")
    broken = _invoke(git_paths, "edit", "mail-check", "--every", "2h")

    assert duplicated.exit_code == 1
    assert "defined in more than one file" in duplicated.output
    assert broken.exit_code == 1
    assert broken.output.startswith("error: mail-check is broken (not valid TOML")
    assert broken.output.rstrip().endswith("fix its file first.")
    assert "Field required" not in duplicated.output + broken.output


def test_edit_of_anything_but_the_schedule_and_remove_are_refused_for_a_routine_an_app_owns(
    git_paths: RoutinesPaths,
) -> None:
    path = write_app_definition(git_paths, "inbox_status", RoutineId("inbox-status"), _APP_ROUTINE_TOML)
    assert _invoke(git_paths, "disable", "inbox-status").exit_code == 0

    for flags in (["--title", "Mail check"], ["--timeout", "5m"], ["--every", "2d", "--what", "Other."]):
        refused = _invoke(git_paths, "edit", "inbox-status", *flags)
        assert refused.exit_code == 1, flags
        assert "error: inbox-status belongs to the app in system/apps/inbox_status/" in refused.output
        assert "system/apps/inbox_status/routines/inbox-status.toml" in refused.output
    removed = _invoke(git_paths, "remove", "inbox-status")
    assert removed.exit_code == 1
    assert "error: inbox-status belongs to the app in system/apps/inbox_status/" in removed.output

    assert path.read_text() == _APP_ROUTINE_TOML
    row = json.loads(_invoke(git_paths, "list", "--format", "json").output)["routines"][0]
    # Still listed, still off, still on the app's schedule: a refused edit changes nothing.
    assert (row["routine_id"], row["health"], row["schedule_text"]) == ("inbox-status", "OFF", "Every day at 7:30 am")


def test_list_and_show_say_in_json_which_app_owns_a_routine_and_what_its_own_schedule_is(
    git_paths: RoutinesPaths,
) -> None:
    """The command's JSON is the app's: a row names the app whose directory holds the file, by the name the
    workspace's record gives it, and while the user's schedule is in place says what the app's own is."""
    app_package = make_user_app(git_paths, "inbox-status")
    write_app_definition(git_paths, app_package, RoutineId("inbox-status"), _APP_ROUTINE_TOML)
    assert _add_command_routine(git_paths, "true").exit_code == 0
    owner_fields = ("owning_app", "is_schedule_only", "has_schedule_override", "app_schedule_text")

    rows = {
        row["routine_id"]: row for row in json.loads(_invoke(git_paths, "list", "--format", "json").output)["routines"]
    }

    assert [rows["inbox-status"][field] for field in owner_fields] == ["inbox-status", True, False, None]
    assert [rows["x"][field] for field in owner_fields] == [None, False, False, None]

    assert _invoke(git_paths, "edit", "inbox-status", "--every", "1w", "--days", "mon").exit_code == 0
    shown = json.loads(_invoke(git_paths, "show", "inbox-status", "--format", "json").output)["row"]

    assert [shown[field] for field in owner_fields] == ["inbox-status", True, True, "Every day at 7:30 am"]
    assert shown["schedule_text"] == "Every week on Monday at 7:30 am"


def test_add_refuses_a_definition_that_does_not_validate_with_the_reason(git_paths: RoutinesPaths) -> None:
    result = _add_command_routine(git_paths, "true", every="15m", at="07:00")
    assert result.exit_code == 1
    assert "a day or longer" in result.output


def test_add_refuses_a_weekday_or_a_moment_it_cannot_read_in_the_commands_words(git_paths: RoutinesPaths) -> None:
    bad_day = _add_command_routine(git_paths, "true", every="1d", days="funday")
    assert bad_day.exit_code == 1
    assert "error: days: 'funday' is not a comma separated list of mon to sun" in bad_day.output

    bad_moment = _invoke(git_paths, "add", "x", "--title", "X", "--what", "Y", "--once", "tomorrow", "--", "true")
    assert bad_moment.exit_code == 1
    assert "error: once: 'tomorrow' is not a moment written as YYYY-MM-DDTHH:MM" in bad_moment.output


def test_add_refuses_both_members_of_an_exclusive_pair(git_paths: RoutinesPaths) -> None:
    both_schedules = _add_command_routine(git_paths, "true", once="2026-11-03T15:00")
    assert both_schedules.exit_code == 1
    assert "--every so often or --once at a moment, not both" in both_schedules.output
    both_actions = _add_command_routine(git_paths, "true", skill="digest")
    assert both_actions.exit_code == 1
    assert "a --skill or a command after --, not both" in both_actions.output
    assert not (git_paths.definitions_dir / "x.toml").exists()


def test_add_needs_a_command_or_a_skill(git_paths: RoutinesPaths) -> None:
    result = _invoke(git_paths, "add", "x", "--title", "X", "--what", "Y", "--every", "1h")
    assert result.exit_code == 1
    assert "exactly one of 'command' and 'skill'" in result.output


def test_disable_and_enable_flip_the_switch_in_the_state(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "true")
    assert _invoke(git_paths, "disable", "x").exit_code == 0
    listing = json.loads(_invoke(git_paths, "list", "--format", "json").output)
    assert listing["routines"][0]["health"] == "OFF"
    assert _invoke(git_paths, "enable", "x").exit_code == 0
    listing = json.loads(_invoke(git_paths, "list", "--format", "json").output)
    assert listing["routines"][0]["health"] == "NOT_RUN_YET"


def test_run_with_wait_runs_in_process_and_reports_the_outcome(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "sh", "-c", "echo ran; exit 0")
    result = _invoke(git_paths, "run", "x", "--wait")
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output.splitlines()[0])
    assert receipt["routine_id"] == "x"
    assert "ran" in _invoke(git_paths, "log", "x").output
    runs = json.loads(_invoke(git_paths, "runs", "x", "--format", "json").output)
    assert runs[0]["outcome"] == "SUCCEEDED"
    assert runs[0]["run_id"] == receipt["run_id"]


def test_a_run_a_chats_agent_starts_is_recorded_as_that_chats_and_a_scheduled_one_never_is(
    git_paths: RoutinesPaths,
) -> None:
    """The chat is named as the chat app names it on every agent it creates: MINDS_CHAT_ID."""
    _add_command_routine(git_paths, "true")
    states = FileStateStore(paths=git_paths)

    detached = _invoke(git_paths, "run", "x", environ={"MINDS_CHAT_ID": "fix-chat"})
    assert detached.exit_code == 0, detached.output
    assert wait_for_last_run(states, RoutineId("x"), 30).requesting_chat_id == "fix-chat"
    waited = _invoke(git_paths, "run", "x", "--wait", environ={"MINDS_CHAT_ID": "caretaker-chat"})
    assert waited.exit_code == 0, waited.output
    last_run = states.read(RoutineId("x")).last_run
    assert last_run is not None and last_run.requesting_chat_id == "caretaker-chat"
    # The tick's run is the schedule's even when an agent's shell ran the tick.
    scheduled = _invoke(
        git_paths, "run", "x", "--wait", "--trigger", "scheduled", environ={"MINDS_CHAT_ID": "caretaker-chat"}
    )
    assert scheduled.exit_code == 0, scheduled.output
    unattributed = _invoke(git_paths, "run", "x", "--wait", environ={"MINDS_CHAT_ID": ""})
    assert unattributed.exit_code == 0, unattributed.output

    runs = json.loads(_invoke(git_paths, "runs", "x", "--format", "json").output)
    assert [run["requesting_chat_id"] for run in runs] == [None, None, "caretaker-chat", "fix-chat"]
    assert "from chat caretaker-chat" in _invoke(git_paths, "runs", "x").output


def test_fix_brief_prints_what_the_fix_button_sends_with_the_failed_runs_output(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "sh", "-c", "echo no such table: inbox >&2; exit 3")
    assert _invoke(git_paths, "run", "x", "--wait").exit_code == 1

    result = _invoke(git_paths, "fix-brief", "x")

    assert result.exit_code == 0, result.output
    # The same brief, from the same place, as the Routines app's Fix button opens its chat on.
    assert result.output.startswith('/assist The routine "X" is not working and I would like it fixed.')
    assert "- Routine id: `x`" in result.output
    assert "## Last run's output\n\n```\nno such table: inbox\n```" in result.output

    unknown = _invoke(git_paths, "fix-brief", "nothing")
    assert unknown.exit_code == 1
    assert "nothing" in unknown.output


def test_a_failed_run_with_wait_exits_one(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "sh", "-c", "exit 2")
    assert _invoke(git_paths, "run", "x", "--wait").exit_code == 1


def test_run_with_a_mistyped_run_id_says_so(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "true")
    result = _invoke(git_paths, "run", "x", "--wait", "--run-id", "not-a-run")
    assert result.exit_code == 1
    assert "There is no run called 'not-a-run'" in result.output


def test_tick_names_what_it_started_and_says_nothing_when_nothing_is_due(git_paths: RoutinesPaths) -> None:
    _add_command_routine(git_paths, "true")
    assert _invoke(git_paths, "disable", "x").exit_code == 0
    assert _invoke(git_paths, "tick").stdout == ""

    # A switched-on routine that never ran is due at once; the run it spawns is waited for so nothing leaks.
    assert _invoke(git_paths, "enable", "x").exit_code == 0
    tick = _invoke(git_paths, "tick")
    assert tick.exit_code == 0
    assert tick.stdout == "started x\n"
    wait_for_last_run(FileStateStore(paths=git_paths), RoutineId("x"), 30)


def test_migrate_cron_prints_what_it_converted_and_what_it_left(
    git_paths: RoutinesPaths, legacy_cron_dir: Path, live_cron_dir: Path
) -> None:
    wrapper = LEGACY_ENV_WRAPPER_PATH
    converted_line = legacy_runner_line("news-sync", "6h", "python3", "sync.py")
    (legacy_cron_dir / "news-sync").write_text(converted_line)
    (live_cron_dir / "news-sync").write_text(converted_line)
    (legacy_cron_dir / "june").write_text(f"0 0 1 6 * root {wrapper} cmd\n")
    environ = {LIVE_CRON_DIR_ENV: str(live_cron_dir)}

    result = _invoke(git_paths, "migrate-cron", environ=environ)

    assert result.exit_code == 0
    assert result.stdout == "converted news-sync\nleft june in place: a schedule naming a month has no routine form\n"
    assert "news-sync" in _invoke(git_paths, "list").output
    # The live copy of a converted entry goes with the durable one; the machine's own /etc/cron.d is never touched.
    assert not (live_cron_dir / "news-sync").exists()
    assert _invoke(git_paths, "migrate-cron", environ=environ).stdout == (
        "left june in place: a schedule naming a month has no routine form\n"
    )


def test_show_of_a_missing_routine_says_so(git_paths: RoutinesPaths) -> None:
    result = _invoke(git_paths, "show", "nothing")
    assert result.exit_code == 1
    assert "There is no routine called 'nothing'" in result.output


def test_log_of_a_missing_routine_or_a_mistyped_run_id_says_so(git_paths: RoutinesPaths) -> None:
    missing = _invoke(git_paths, "log", "nothing")
    assert missing.exit_code == 1
    assert "There is no routine called 'nothing'" in missing.output

    _invoke(git_paths, "add", "hello", "--title", "Hello", "--what", "Says hello.", "--every", "1d", "--", "true")
    mistyped = _invoke(git_paths, "log", "hello", "not-a-run")
    assert mistyped.exit_code == 1
    assert "There is no run called 'not-a-run'" in mistyped.output

    never_ran = RunId.generate()
    unknown = _invoke(git_paths, "log", "hello", str(never_ran))
    assert unknown.exit_code == 1
    assert f"There is no run called '{never_ran}'" in unknown.output


def test_a_wake_takes_its_title_and_timeout_from_the_routine_unless_told_otherwise() -> None:
    definition = RoutineDefinition.model_validate(
        {"title": "Weekly check-up", "what": "Checks.", "every": "1w", "command": ["true"], "timeout": "2h"}
    )
    caretaker = RoutineId("caretaker")

    from_definition = wake_defaults(definition, caretaker, None, None)
    assert (from_definition.title, str(from_definition.timeout)) == ("Weekly check-up", "2h")

    from_flags = wake_defaults(definition, caretaker, "Check-up", "30m")
    assert (from_flags.title, str(from_flags.timeout)) == ("Check-up", "30m")

    undefined = wake_defaults(None, caretaker, None, None)
    assert (undefined.title, str(undefined.timeout)) == ("Caretaker", DEFAULT_WAKE_TIMEOUT)


def test_a_wake_inside_a_run_stops_before_the_runs_own_deadline() -> None:
    run_id = RunId.generate()
    started_ten_minutes_ago = CurrentRun(
        run_id=run_id, pid=1, trigger=RunTrigger.SCHEDULED, started_at=TEST_NOW - timedelta(minutes=10)
    )
    timeout = timedelta(hours=2)

    wait = wait_within_run(started_ten_minutes_ago, run_id, timeout, timeout, TEST_NOW)
    assert wait == timeout - timedelta(minutes=10) - WAKE_MARGIN_BEFORE_RUN_DEADLINE
    # A shorter wait (a --timeout flag) is kept; a longer one is capped at what is left of the run.
    assert wait_within_run(started_ten_minutes_ago, run_id, timeout, timedelta(minutes=10), TEST_NOW) == timedelta(
        minutes=10
    )
    assert wait_within_run(started_ten_minutes_ago, run_id, timeout, timedelta(hours=3), TEST_NOW) == wait

    nearly_over = CurrentRun(run_id=run_id, pid=1, trigger=RunTrigger.SCHEDULED, started_at=TEST_NOW - timeout)
    assert wait_within_run(nearly_over, run_id, timeout, timeout, TEST_NOW) == LEAST_WAKE_WAIT
    # A state that names another run, or none, says nothing about this one.
    assert wait_within_run(None, run_id, timeout, timeout, TEST_NOW) == timeout
    assert wait_within_run(started_ten_minutes_ago, RunId.generate(), timeout, timeout, TEST_NOW) == timeout


def test_the_run_a_wake_is_inside_is_the_one_its_environment_names() -> None:
    caretaker = RoutineId("caretaker")
    run_id = RunId.generate()
    assert run_routine_of(None, {ROUTINE_ID_ENV: "nightly-check"}, caretaker) is None
    assert run_routine_of(run_id, {ROUTINE_ID_ENV: "nightly-check"}, caretaker) == RoutineId("nightly-check")
    # A run that did not name its routine is taken to be the wanted routine's own.
    assert run_routine_of(run_id, {}, caretaker) == caretaker


def test_a_wake_leaves_its_chat_on_the_run_only_when_the_chat_is_the_runs_own_routines() -> None:
    outcome = WakeOutcome(
        outcome=RunOutcome.TIMED_OUT,
        summary="Checked.",
        chat_id="agent-1",
        warnings=(RunWarning.RESTARTED_PREVIOUS_RUN,),
    )
    own = wake_run_result(outcome, RoutineId("caretaker"), "caretaker")
    assert (own.summary, own.chat_id) == ("Checked.", "agent-1")
    # How the wake ended, and what it had to say, are the run's too.
    assert (own.outcome, own.warnings) == (RunOutcome.TIMED_OUT, (RunWarning.RESTARTED_PREVIOUS_RUN,))
    # A command routine that wakes another routine's chat does not adopt that chat.
    other = wake_run_result(outcome, RoutineId("caretaker"), "nightly-check")
    assert (other.summary, other.chat_id) == ("Checked.", None)


def test_wake_refuses_a_timeout_that_is_not_a_duration_in_the_commands_words(git_paths: RoutinesPaths) -> None:
    result = _invoke(git_paths, "wake", "caretaker", "--timeout", "soon")
    assert result.exit_code == 1
    assert "error: 'soon' is not a duration" in result.output


def test_report_failure_fails_the_command_run_it_is_in_else_its_routine_chats_wake_and_refuses_elsewhere(
    git_paths: RoutinesPaths, tmp_path: Path
) -> None:
    """The chat is named as the chat app names it on every agent it creates: MINDS_CHAT_ID."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    FileStateStore(paths=git_paths).update(
        RoutineId("digest"), lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "c1"))
    )

    # A command run's report goes to its result file, even when it also runs in a routine's chat.
    in_run = _invoke(
        git_paths,
        "report-failure",
        "The feed refused the fetch.",
        environ={RUN_DIR_ENV: str(run_dir), "MINDS_CHAT_ID": "c1"},
    )
    assert in_run.exit_code == 0, in_run.output
    assert RunResult.model_validate_json((run_dir / RESULT_FILENAME).read_text()) == RunResult(
        summary="The feed refused the fetch.", outcome=RunOutcome.FAILED
    )
    assert take_failure_report(git_paths, RoutineId("digest")) is None

    in_chat = _invoke(git_paths, "report-failure", "The Gmail sign-in has expired.", environ={"MINDS_CHAT_ID": "c1"})
    assert in_chat.exit_code == 0, in_chat.output
    report = take_failure_report(git_paths, RoutineId("digest"))
    assert report is not None and report.summary == "The Gmail sign-in has expired."

    elsewhere = _invoke(git_paths, "report-failure", "Something failed.", environ={"MINDS_CHAT_ID": "c-ordinary"})
    assert elsewhere.exit_code == 1
    assert "error: There is no routine run to report on" in elsewhere.output


def _serve_the_digest_chat(git_paths: RoutinesPaths, http_server: FakeHttpServer) -> None:
    """The chat app the registry names, where the digest's state names the chat c1, listed idle, whose recurrence
    the agent answers after the event that opens it."""
    registry = git_paths.repo_root / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True)
    registry.write_text(f'[[apps]]\nname = "chat"\nurl = "{http_server.url}"\n')
    FileStateStore(paths=git_paths).update(
        RoutineId("digest"), lambda state: state.model_copy_update(to_update(state.field_ref().chat_id, "c1"))
    )
    http_server.answer("GET", "/api/chats", (200, {"chats": [{"chat_id": "c1", "status": "idle"}]}))
    http_server.answer(
        "GET",
        "/api/chats/c1/events?after=c1%3Aswitch%3A41&limit=200",
        (200, {"events": [{"event_id": "e2", "type": "assistant_message", "text": "Done: 3 summarized.\nMore."}]}),
    )


def test_a_wake_inside_a_run_starts_a_recurrence_of_the_routines_chat_and_leaves_its_result_for_the_run(
    git_paths: RoutinesPaths, http_server: FakeHttpServer
) -> None:
    """What the Caretaker's check runs: one call of newRecurrence through the chat app the registry names, no
    /clear, and the agent's answer and the chat in the run directory's result.json for the runner to record."""
    _serve_the_digest_chat(git_paths, http_server)
    http_server.answer("POST", DIGEST_RECURRENCES_PATH, (200, STARTED_ON_C1))
    routine_id = RoutineId("digest")
    run_id = RunId.generate()
    run_dir = git_paths.run_dir(routine_id, run_id)
    run_dir.mkdir(parents=True)

    result = _invoke(
        git_paths,
        "wake",
        "digest",
        environ={RUN_ID_ENV: str(run_id), ROUTINE_ID_ENV: str(routine_id), RUN_DIR_ENV: str(run_dir)},
    )

    assert result.exit_code == 0, result.output
    assert result.stdout == "succeeded: Done: 3 summarized.\n"
    posts = [request for request in http_server.requests if request.method == "POST"]
    assert [request.path for request in posts] == [DIGEST_RECURRENCES_PATH]
    assert posts[0].body is not None and posts[0].body["opening_message"] == "/digest"
    assert "/clear" not in json.dumps([request.body for request in http_server.requests])
    written = RunResult.model_validate_json((run_dir / "result.json").read_text())
    assert written == RunResult(summary="Done: 3 summarized.", chat_id="c1", outcome=RunOutcome.SUCCEEDED)


def test_each_wake_calls_with_an_id_of_its_own_inside_one_run_or_outside_any_and_keeps_it_for_its_repeats(
    git_paths: RoutinesPaths, http_server: FakeHttpServer
) -> None:
    """Two wakes inside one command run are two calls, not a repeat of one; a wake asks again under its own id."""
    _serve_the_digest_chat(git_paths, http_server)
    http_server.answer(
        "POST", DIGEST_RECURRENCES_PATH, (503, {"detail": "agent list not known yet"}), (200, STARTED_ON_C1)
    )
    run_id = RunId.generate()
    inside_a_run = {RUN_ID_ENV: str(run_id), ROUTINE_ID_ENV: "nightly-check"}

    results = [
        _invoke(git_paths, "wake", "digest", "--routine", "digest", environ=inside_a_run),
        _invoke(git_paths, "wake", "digest", "--routine", "digest", environ=inside_a_run),
        _invoke(git_paths, "wake", "digest"),
        _invoke(git_paths, "wake", "digest"),
    ]

    assert [result.exit_code for result in results] == [0, 0, 0, 0], [result.output for result in results]
    request_ids = [
        request.body["request_id"] for request in http_server.requests if request.method == "POST" and request.body
    ]
    assert len(request_ids) == 5
    assert request_ids[0] == request_ids[1], "the first wake's repeat after the 503 keeps its id"
    assert len(set(request_ids[1:])) == 4
    assert str(run_id) not in request_ids
