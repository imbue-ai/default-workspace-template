import json
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner
from click.testing import Result

from app_error_scan.data_types import LogPosition
from app_manifest.hardening import HardenOperation
from app_manifest.hardening import mark_hardened
from app_manifest.hardening import marker_path
from app_manifest.hardening import read_marker
from app_manifest.scope import parse_creation_spec
from app_manifest.testing import commit_everything
from app_manifest.testing import merge_branch
from app_manifest.testing import run_git
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_app_record
from caretaker.agents import AgentListing
from caretaker.agents import ListedAgent
from caretaker.agents import TurnStanding
from caretaker.check import Briefing
from caretaker.check import CheckDecision
from caretaker.check import WEEKLY_NOTE_EVERY
from caretaker.check import WakeReason
from caretaker.cli import CARETAKER_ROUTINE_ID
from caretaker.cli import caretaker
from caretaker.cli import clean_up_stopped_agents
from caretaker.cli import find_next_pass
from caretaker.cli import forget_unheard_wake
from caretaker.cli import is_harden_time
from caretaker.cli import perform_check
from caretaker.cli import read_hardening
from caretaker.cli import read_stale_state
from caretaker.cli import wait_for_tonights_update
from caretaker.findings import Finding
from caretaker.findings import GatheredFindings
from caretaker.quiet_hours import read_quiet_hours
from caretaker.state import CaretakerState
from caretaker.state import CaretakerStateStore
from caretaker.state import FindingKind
from caretaker.state import FindingStatus
from caretaker.state import PassStatus
from caretaker.state import UpdateWait
from caretaker.testing import TEST_NOW
from caretaker.testing import make_finding
from caretaker.testing import mngr_agent
from caretaker.testing import serve_chat_app
from caretaker.testing import services_agent
from caretaker.testing import stand_in_mngr
from caretaker.testing import write_ticket
from caretaker.tickets import AgentStanding
from caretaker.updates import NO_UPDATE
from caretaker.updates import UpdateNight
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from oom_priority.app_registry import ENV_APPS_FILE
from oom_priority.testing import chat_app_agent
from routines.data_types import RoutineRow
from routines.mock_http_server_test import FakeHttpServer
from routines.paths import RoutinesPaths
from routines.primitives import RunId
from routines.runner import RESUMES_RUN_ID_ENV
from routines.runner import RUN_ID_ENV
from routines.service import RoutinesService
from routines.service import build_service
from workspace_update_control.settings import take_update_settings
from workspace_update_control.testing import update_settings_document

_CRASHED_SERVICE = make_finding("service:notes", FindingKind.SERVICE, "FATAL")
# The chat app lists no agents, as in a workspace where nobody is at work.
_NOBODY = AgentListing(agents=(), is_complete=True, chat_app_problem=None)


def _run_cli(*arguments: str) -> Result:
    return CliRunner().invoke(caretaker, list(arguments))


def _service(root: Path) -> RoutinesService:
    return build_service(RoutinesPaths(repo_root=root), {})


def _perform_check(
    root: Path,
    findings: Sequence[Finding],
    after: timedelta,
    listing: AgentListing = _NOBODY,
    update: UpdateNight = NO_UPDATE,
) -> CheckDecision:
    """Run the check as the routine does, with ``findings`` as what its probes found, ``listing`` as who is at work
    and ``update`` as the night's update."""

    def read_findings(
        rows: Sequence[RoutineRow], weekly_note_since: datetime, log_positions: Sequence[LogPosition]
    ) -> GatheredFindings:
        return GatheredFindings(findings=tuple(findings), log_positions=())

    decision, _ = perform_check(
        root,
        _service(root),
        CaretakerStateStore(repo_root=root),
        CARETAKER_ROUTINE_ID,
        read_findings,
        lambda: listing,
        lambda: (),
        TEST_NOW + after,
        update,
    )
    return decision


def _check(root: Path, findings: Sequence[Finding], after: timedelta) -> bool:
    """Run the check as the routine does, with ``findings`` as what its probes found; answers whether it wakes the chat."""
    return _perform_check(root, findings, after).is_waking


def _start(root: Path) -> None:
    """The check's first run, the day before the tests' first night, which only starts the clock."""
    assert not _check(root, (), timedelta(days=-1))


def _briefing(root: Path) -> Briefing:
    return Briefing.model_validate_json(CaretakerStateStore(repo_root=root).briefing_path.read_text())


def _git(root: Path, *arguments: str) -> str:
    return run_git(root, arguments).strip()


def _build_app(root: Path, name: str) -> None:
    """Commit an app the workspace built: its manifest, its icon and its record."""
    write_app_manifest(root, name, f'name = "{name}"\ndisplay_name = "{name}"\nicon = "icon.svg"\n', True)
    write_app_record(root, name, name, {})
    commit_everything(root, f"Build {name}")


def test_the_first_check_introduces_the_caretaker_and_a_yes_puts_it_to_work(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    _build_app(caretaker_workspace, "news")

    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(0))
    introduction = _briefing(caretaker_workspace)
    assert introduction.reasons == (WakeReason.INTRODUCTION,)
    assert [problem.key for problem in introduction.problems] == ["service:notes"]
    assert introduction.passes_to_harden == ()

    # Unanswered, the same problem the night after wakes no one.
    assert not _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=1))

    assert _run_cli("consent", "yes").exit_code == 0

    # From the next check on it repairs what it had only reported, and hardens what was never hardened.
    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=2))
    working = _briefing(caretaker_workspace)
    assert working.reasons == (WakeReason.PROBLEM, WakeReason.HARDEN)
    assert [creation.creation for creation in working.passes_to_harden[0].creations] == ["app:news"]


def test_a_check_from_a_pool_hosts_bake_does_not_bring_the_introduction_at_handover(caretaker_workspace: Path) -> None:
    # The bake's boot ran the routine days before anyone was handed the workspace.
    _start(caretaker_workspace)

    assert _run_cli("handed-over").exit_code == 0

    # The run the routine catches up on at handover only starts the clock again; the introduction is the night after.
    assert not _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=3))
    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=4))
    assert _briefing(caretaker_workspace).reasons == (WakeReason.INTRODUCTION,)


def test_the_check_marks_passes_from_before_markers_once_whatever_the_answer(caretaker_workspace: Path) -> None:
    _build_app(caretaker_workspace, "news")
    merge = merge_branch(
        caretaker_workspace,
        "mngr/crystallize-news",
        {"system/apps/news/server_test.py": "def test_port() -> None:\n    pass\n"},
        "Merge crystallize-news: tested",
    )
    news = parse_creation_spec("app:news")

    # The first run, which asks nothing and has no answer yet, writes the marker.
    _start(caretaker_workspace)

    marker = read_marker(caretaker_workspace, news)
    assert marker is not None and (marker.commit, marker.operation) == (merge, HardenOperation.BACKFILL)
    assert CaretakerStateStore(repo_root=caretaker_workspace).read().markers_backfilled_at is not None

    # It is done once: a marker lost later is not written again.
    marker_path(caretaker_workspace, news).unlink()
    _check(caretaker_workspace, (), timedelta(0))
    assert read_marker(caretaker_workspace, news) is None


def test_a_backfill_that_could_not_write_its_markers_is_tried_again(caretaker_workspace: Path) -> None:
    _build_app(caretaker_workspace, "news")
    merge = merge_branch(
        caretaker_workspace,
        "mngr/crystallize-news",
        {"system/apps/news/server_test.py": "def test_port() -> None:\n    pass\n"},
        "Merge crystallize-news: tested",
    )
    news = parse_creation_spec("app:news")
    # A file where the markers' folder goes, so no marker can be written there.
    blocker = marker_path(caretaker_workspace, news).parent
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("")

    _start(caretaker_workspace)

    assert CaretakerStateStore(repo_root=caretaker_workspace).read().markers_backfilled_at is None

    blocker.unlink()
    _check(caretaker_workspace, (), timedelta(0))

    marker = read_marker(caretaker_workspace, news)
    assert marker is not None and marker.commit == merge
    assert CaretakerStateStore(repo_root=caretaker_workspace).read().markers_backfilled_at is not None


def test_a_no_turns_the_routine_off_and_turning_it_back_on_is_a_yes(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    _check(caretaker_workspace, (), timedelta(0))

    refused = _run_cli("consent", "no")

    assert refused.exit_code == 0, refused.output
    assert "Routines app" in refused.output
    service = _service(caretaker_workspace)
    assert not service.row(CARETAKER_ROUTINE_ID).is_enabled
    assert not _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=1))

    service.set_enabled(CARETAKER_ROUTINE_ID, True)

    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=2))
    assert _briefing(caretaker_workspace).reasons == (WakeReason.PROBLEM,)


def test_moving_quiet_hours_moves_the_workspaces_own_hours_and_the_routines_time(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    take_update_settings(update_settings_document())
    routine_file = caretaker_workspace / "system/routines/caretaker.toml"
    file_before = routine_file.read_bytes()
    head_before = _git(caretaker_workspace, "rev-parse", "HEAD")

    moved = _run_cli("quiet-hours", "set", "22", "4")

    assert moved.exit_code == 0, moved.output
    assert _run_cli("quiet-hours", "show").output.strip() == "22:00 to 04:00 (UTC; this workspace's own hours)"
    definition = _service(caretaker_workspace).effective(CARETAKER_ROUTINE_ID).definition
    assert definition is not None and definition.at == "22:00"
    # The time is kept in the routine's state: its file and the workspace's history are left as they are.
    assert routine_file.read_bytes() == file_before
    assert _git(caretaker_workspace, "rev-parse", "HEAD") == head_before

    refused = _run_cli("quiet-hours", "set", "3", "3")
    assert refused.exit_code != 0
    assert "differ" in refused.output


def test_the_check_moves_the_routine_when_the_hours_were_changed_elsewhere(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    take_update_settings(update_settings_document(window_start_hour=1, window_end_hour=4))

    _check(caretaker_workspace, (), timedelta(0))

    definition = _service(caretaker_workspace).effective(CARETAKER_ROUTINE_ID).definition
    assert definition is not None and definition.at == "01:00"


def test_the_outcome_of_a_repair_is_recorded_and_an_unknown_finding_is_refused(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    _check(caretaker_workspace, (), timedelta(0))
    _run_cli("consent", "yes")
    _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=1))

    assert _run_cli("finding", "service:notes", "failed").exit_code == 0

    (record,) = CaretakerStateStore(repo_root=caretaker_workspace).read().findings
    assert record.status is FindingStatus.REPAIR_FAILED
    assert not _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=2))
    unknown = _run_cli("finding", "service:nope", "resolved")
    assert unknown.exit_code != 0
    assert "service:notes" in unknown.output


def test_a_repair_that_failed_right_after_the_yes_does_not_wake_the_chat_again(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(0))

    # The yes and the repair the introduction left alone, in one turn.
    assert _run_cli("consent", "yes").exit_code == 0
    assert _run_cli("finding", "service:notes", "failed").exit_code == 0

    assert not _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(days=1))


def test_a_problem_the_user_dismissed_stays_quiet_through_their_yes_and_its_return_until_it_worsens(
    caretaker_workspace: Path,
) -> None:
    low_disk = make_finding("disk", FindingKind.DISK, "LOW")
    _start(caretaker_workspace)
    assert _check(caretaker_workspace, (), timedelta(0))
    assert _check(caretaker_workspace, (low_disk,), timedelta(days=1))

    # The user explains it is no problem, and later says yes.
    assert _run_cli("finding", "disk", "dismissed").exit_code == 0
    assert _run_cli("consent", "yes").exit_code == 0

    (record,) = CaretakerStateStore(repo_root=caretaker_workspace).read().findings
    assert record.status is FindingStatus.DISMISSED
    assert not _check(caretaker_workspace, (low_disk,), timedelta(days=2))
    # It goes away for a night and comes back as it was.
    assert not _check(caretaker_workspace, (), timedelta(days=3))
    assert not _check(caretaker_workspace, (low_disk,), timedelta(days=4))
    assert _check(caretaker_workspace, (make_finding("disk", FindingKind.DISK, "CRITICAL"),), timedelta(days=5))


def test_passes_are_handed_out_one_at_a_time_and_a_failed_one_waits_for_a_change(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    _build_app(caretaker_workspace, "news")
    _build_app(caretaker_workspace, "weather")
    _check(caretaker_workspace, (), timedelta(0))
    store = CaretakerStateStore(repo_root=caretaker_workspace)

    def next_pass(is_inside_quiet_hours: bool, is_update_holding: bool = False) -> tuple[list[str], str]:
        answer = find_next_pass(
            store.read(), read_hardening(caretaker_workspace), is_inside_quiet_hours, is_update_holding
        )
        return (
            [] if answer.next is None else [creation.creation for creation in answer.next.creations],
            answer.reason,
        )

    assert next_pass(True) == ([], "The user has not said yes, so no pass starts.")
    _run_cli("consent", "yes")

    # Oldest unhardened work first, and only inside quiet hours.
    assert next_pass(True)[0] == ["app:news"]
    assert next_pass(False) == ([], "It is outside quiet hours, so no pass starts until they next open.")
    assert next_pass(True, is_update_holding=True) == (
        [],
        "The workspace's update is running or waiting on the user, so no pass starts beside it.",
    )
    started = _run_cli("pass", "news", "started", "--creation", "app:news", "--worker", "crystallize-news")
    assert started.exit_code == 0, started.output
    assert next_pass(True) == ([], "A pass is in flight (news); finish it first.")
    # A pass in flight is not carried on beside the update either, though it is still named.
    assert next_pass(True, is_update_holding=True) == (
        [],
        "A pass is in flight (news), but the workspace's update is running or waiting on the user, so it is not "
        "carried on beside it.",
    )

    assert _run_cli("pass", "news", "failed").exit_code == 0
    (record,) = store.read().passes
    assert record.status is PassStatus.FAILED
    assert record.commits_at_failure == {
        "app:news": _git(caretaker_workspace, "log", "--format=%H", "-1", "--", "system/apps/news")
    }
    assert next_pass(True)[0] == ["app:weather"]

    # A pass that merged is marked, and is recorded as done.
    _run_cli("pass", "weather", "started", "--creation", "app:weather", "--worker", "crystallize-weather")
    mark_hardened(
        caretaker_workspace, [parse_creation_spec("app:weather")], "HEAD", HardenOperation.CRYSTALLIZE, TEST_NOW
    )
    assert _run_cli("pass", "weather", "done").exit_code == 0
    assert next_pass(True) == ([], "No pass is owed that may start.")

    # A pass another chat is leading is recorded without ever being started here, and is left until it changes.
    _build_app(caretaker_workspace, "podcasts")
    assert next_pass(True)[0] == ["app:podcasts"]
    left = _run_cli("pass", "podcasts", "failed", "--creation", "app:podcasts", "--worker", "update-podcasts")
    assert left.exit_code == 0, left.output
    assert next_pass(True) == ([], "No pass is owed that may start.")
    assert _run_cli("pass", "nothing", "failed").exit_code != 0

    (caretaker_workspace / "system" / "apps" / "news" / "server.py").write_text("PORT = 1\n")
    commit_everything(caretaker_workspace, "Change news")
    assert next_pass(True)[0] == ["app:news"]
    assert json.loads(_run_cli("next-pass").output).keys() == {"next", "reason"}


def test_a_wake_that_never_reached_the_chat_is_decided_again_at_the_next_check(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    store = CaretakerStateStore(repo_root=caretaker_workspace)

    def read_findings(
        rows: Sequence[RoutineRow], weekly_note_since: datetime, log_positions: Sequence[LogPosition]
    ) -> GatheredFindings:
        return GatheredFindings(findings=(_CRASHED_SERVICE,), log_positions=())

    decision, state_before = perform_check(
        caretaker_workspace,
        _service(caretaker_workspace),
        store,
        CARETAKER_ROUTINE_ID,
        read_findings,
        lambda: _NOBODY,
        lambda: (),
        TEST_NOW,
        NO_UPDATE,
    )
    assert decision.briefing.reasons == (WakeReason.INTRODUCTION,)

    # The chat could not be woken, so the introduction is still owed.
    assert forget_unheard_wake(store, decision, state_before)
    assert _check(caretaker_workspace, (_CRASHED_SERVICE,), timedelta(minutes=2))
    assert _briefing(caretaker_workspace).reasons == (WakeReason.INTRODUCTION,)

    # A chat that was there and recorded something is not asked to start over.
    decision, state_before = perform_check(
        caretaker_workspace,
        _service(caretaker_workspace),
        store,
        CARETAKER_ROUTINE_ID,
        read_findings,
        lambda: _NOBODY,
        lambda: (),
        TEST_NOW + timedelta(days=8),
        NO_UPDATE,
    )
    assert decision.briefing.reasons == (WakeReason.UNANSWERED_REMINDER,)
    assert _run_cli("consent", "yes").exit_code == 0
    assert not forget_unheard_wake(store, decision, state_before)
    assert store.read().consent is True


def test_the_log_scan_moves_on_only_when_a_weekly_note_goes_out(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    assert _check(caretaker_workspace, (), timedelta(0))
    assert _run_cli("consent", "yes").exit_code == 0
    store = CaretakerStateStore(repo_root=caretaker_workspace)
    log_errors = make_finding("log-errors", FindingKind.LOG_ERRORS, "news-stderr.log")
    handed: list[tuple[LogPosition, ...]] = []

    def scanned_to(offset: int) -> tuple[LogPosition, ...]:
        return (LogPosition(path=Path("/var/log/supervisor/news-stderr.log"), device=1, inode=2, offset=offset),)

    def check(after: timedelta, offset: int) -> tuple[CheckDecision, CaretakerState]:
        def read_findings(
            rows: Sequence[RoutineRow], weekly_note_since: datetime, log_positions: Sequence[LogPosition]
        ) -> GatheredFindings:
            handed.append(tuple(log_positions))
            return GatheredFindings(findings=(log_errors,), log_positions=scanned_to(offset))

        return perform_check(
            caretaker_workspace,
            _service(caretaker_workspace),
            store,
            CARETAKER_ROUTINE_ID,
            read_findings,
            lambda: _NOBODY,
            lambda: (),
            TEST_NOW + after,
            NO_UPDATE,
        )

    # The first note goes out, and the next scan starts where its scan stopped.
    first, _ = check(timedelta(hours=1), 100)
    assert first.briefing.reasons == (WakeReason.WEEKLY_NOTE,)
    assert store.read().log_positions == scanned_to(100)

    # A night with no note scans from there again and moves nothing.
    assert not check(timedelta(days=1), 150)[0].is_waking
    assert (handed[-1], store.read().log_positions) == (scanned_to(100), scanned_to(100))

    # A note that never reached the chat is put back, so what it would have told is told next time.
    unheard, state_before = check(WEEKLY_NOTE_EVERY + timedelta(hours=1), 200)
    assert store.read().log_positions == scanned_to(200)
    assert forget_unheard_wake(store, unheard, state_before)
    assert store.read().log_positions == scanned_to(100)


def test_built_in_issues_wait_in_the_pending_report_until_it_is_sent(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    for arguments in (
        ("--title", "Menu path is relative", "--details", "Root cause: registry.py", "--ticket", "wor-xi0k"),
        ("--title", "Chat links replace the chat", "--details", "Root cause: links.ts"),
        # Found again: replaces the first, not listed twice.
        ("--title", "Menu path is relative", "--details", "Root cause: registry.py:12", "--file", "data/.tasks/r.md"),
    ):
        assert _run_cli("report", "add", *arguments).exit_code == 0

    pending = json.loads(_run_cli("report", "show").output)
    assert [(issue["title"], issue["details"]) for issue in pending] == [
        ("Chat links replace the chat", "Root cause: links.ts"),
        ("Menu path is relative", "Root cause: registry.py:12"),
    ]

    sent = json.loads(_run_cli("report", "sent").output)

    assert sent == pending
    assert json.loads(_run_cli("report", "show").output) == []


def _agent(name: str, state: str, is_busy: bool, is_archived: bool) -> ListedAgent:
    return ListedAgent(name=NonEmptyStr(name), state=state, is_busy=is_busy, is_archived=is_archived)


def test_each_stale_tickets_holder_and_worker_is_looked_up_among_the_listed_agents(caretaker_workspace: Path) -> None:
    tickets = caretaker_workspace / "data" / ".tickets"
    two_days_ago = TEST_NOW - timedelta(days=2)
    write_ticket(tickets, "wor-1", "editing service notes", "in_progress", two_days_ago, "assignee: trip\n", "")
    write_ticket(tickets, "wor-2", "editing service digest", "in_progress", two_days_ago, "assignee: inbox\n", "")
    write_ticket(tickets, "wor-3", "crystallize news", "in_progress", two_days_ago, "assignee: inbox\n", "")
    write_ticket(
        tickets,
        "wor-4",
        "update app:weather",
        "in_progress",
        two_days_ago,
        "assignee: old\n",
        "Worker: update-weather",
    )
    write_ticket(tickets, "wor-5", "Fix the digest", "open", two_days_ago, "", "")
    agents = (
        # Busy waiting on its own background task is still busy: it will come back to its lease.
        _agent("trip", "WAITING", True, False),
        _agent("inbox", "WAITING", False, False),
        _agent("crystallize-news", "STOPPED", False, True),
    )

    stale = read_stale_state(
        caretaker_workspace, TEST_NOW, AgentListing(agents=agents, is_complete=True, chat_app_problem=None)
    )

    assert [(ticket.ticket_id, ticket.holder_standing, ticket.worker_standing) for ticket in stale.tickets] == [
        ("wor-1", AgentStanding.BUSY, None),
        ("wor-2", AgentStanding.IDLE, None),
        ("wor-3", AgentStanding.IDLE, AgentStanding.ARCHIVED),
        ("wor-4", AgentStanding.GONE, AgentStanding.GONE),
        ("wor-5", None, None),
    ]

    # A listing mngr could not finish says nothing of the agents it left out.
    partial = read_stale_state(
        caretaker_workspace, TEST_NOW, AgentListing(agents=agents, is_complete=False, chat_app_problem="503")
    )
    assert [(ticket.ticket_id, ticket.holder_standing, ticket.worker_standing) for ticket in partial.tickets] == [
        ("wor-1", AgentStanding.BUSY, None),
        ("wor-2", AgentStanding.IDLE, None),
        ("wor-3", AgentStanding.IDLE, AgentStanding.ARCHIVED),
        ("wor-4", AgentStanding.UNKNOWN, AgentStanding.UNKNOWN),
        ("wor-5", None, None),
    ]

    # With nobody able to list the agents, nothing is known about anyone, which the Caretaker reads as busy.
    unknown = read_stale_state(
        caretaker_workspace, TEST_NOW, AgentListing(agents=None, is_complete=False, chat_app_problem="503")
    )
    assert {ticket.holder_standing for ticket in unknown.tickets if ticket.holder} == {AgentStanding.UNKNOWN}


def test_a_chat_app_that_cannot_list_the_agents_is_a_problem_the_check_wakes_the_caretaker_for(
    caretaker_workspace: Path,
) -> None:
    _start(caretaker_workspace)
    assert _check(caretaker_workspace, (), timedelta(0))
    assert _run_cli("consent", "yes").exit_code == 0
    unlisted = AgentListing(agents=(), is_complete=True, chat_app_problem="the chat app answered 503")

    unreadable = _perform_check(caretaker_workspace, (), timedelta(days=1), listing=unlisted)
    assert [problem.key for problem in unreadable.briefing.problems] == ["chat-app:agent-listing"]

    # A chat app whose program is down is that service's problem, which says more.
    chat_down = make_finding("service:chat", FindingKind.SERVICE, "FATAL")
    chat_down_check = _perform_check(caretaker_workspace, (chat_down,), timedelta(days=2), listing=unlisted)
    assert [problem.key for problem in chat_down_check.briefing.problems] == ["service:chat"]


def test_in_turn_answers_from_the_agents_lifecycle_and_says_when_nobody_can_tell(
    caretaker_workspace: Path, http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENV_APPS_FILE, raising=False)
    # No chat app registered and mngr broken: nobody can tell.
    for key, value in stand_in_mngr(caretaker_workspace / "broken-mngr", [], 1).items():
        monkeypatch.setenv(key, value)
    assert _run_cli("in-turn", "trip").output.strip() == TurnStanding.UNKNOWN

    # No chat app, but mngr answers.
    for key, value in stand_in_mngr(
        caretaker_workspace / "mngr",
        [
            services_agent(),
            mngr_agent("agent-trip", "trip", "RUNNING", {}),
            mngr_agent("agent-unseen", "unseen", "UNKNOWN", {}),
        ],
        0,
    ).items():
        monkeypatch.setenv(key, value)
    assert _run_cli("in-turn", "trip").output.strip() == TurnStanding.IN_TURN
    # mngr could not observe that agent, so nobody can tell.
    assert _run_cli("in-turn", "unseen").output.strip() == TurnStanding.UNKNOWN

    serve_chat_app(
        caretaker_workspace,
        http_server,
        [
            chat_app_agent("agent-trip", name="trip", state="RUNNING", is_busy=True),
            # Waiting on its own worker: busy, but between turns, so its lease is not waited out.
            chat_app_agent("agent-inbox", name="inbox", state="WAITING", is_busy=True),
        ],
    )

    assert _run_cli("in-turn", "trip").output.strip() == TurnStanding.IN_TURN
    assert _run_cli("in-turn", "inbox").output.strip() == TurnStanding.NOT_IN_TURN
    assert _run_cli("in-turn", "gone").output.strip() == TurnStanding.NOT_IN_TURN


def test_a_night_whose_update_ran_past_quiet_hours_still_hands_out_its_passes(caretaker_workspace: Path) -> None:
    _start(caretaker_workspace)
    _build_app(caretaker_workspace, "news")
    assert _check(caretaker_workspace, (), timedelta(0))
    assert _run_cli("consent", "yes").exit_code == 0
    # Quiet hours close at 05:00. The check began at 02:00 and waited three and a half hours for an update, so
    # at 05:30 it may still start passes, until 08:30.
    after_quiet_hours = timedelta(hours=2, minutes=30)
    night = NO_UPDATE.model_copy_update(
        to_update(NO_UPDATE.field_ref().waited_seconds, 3.5 * 3600),
        to_update(NO_UPDATE.field_ref().harden_until, TEST_NOW + timedelta(hours=5, minutes=30)),
    )

    decision = _perform_check(caretaker_workspace, (), after_quiet_hours, update=night)

    store = CaretakerStateStore(repo_root=caretaker_workspace)
    assert decision.briefing.reasons == (WakeReason.HARDEN,)
    assert store.read().harden_until == night.harden_until
    assert is_harden_time(read_quiet_hours(), store.read().harden_until, TEST_NOW + after_quiet_hours)
    assert not is_harden_time(read_quiet_hours(), store.read().harden_until, TEST_NOW + timedelta(hours=6))


def test_the_nightly_cleanup_stops_the_chats_whose_process_ended_and_says_how_many(
    caretaker_workspace: Path, http_server: FakeHttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OOM_PRIORITY_RUNTIME_DIR", str(caretaker_workspace / "runtime"))
    serve_chat_app(
        caretaker_workspace,
        http_server,
        [
            chat_app_agent("agent-shed", name="trip", state="DONE"),
            chat_app_agent("agent-crashed", name="inbox", state="DONE"),
            chat_app_agent("agent-idle", name="notes", state="WAITING"),
        ],
    )
    http_server.answer("POST", "/api/chats/agent-shed/stop", (200, {"ok": True}))
    http_server.answer("POST", "/api/chats/agent-crashed/stop", (409, {"detail": "This chat is converging"}))

    summary = clean_up_stopped_agents(caretaker_workspace)

    assert summary == "Cleaned up 1 stopped agent. 1 could not be."
    assert [request.path for request in http_server.requests if request.method == "POST"] == [
        "/api/chats/agent-shed/stop",
        "/api/chats/agent-crashed/stop",
    ]


def test_a_check_that_takes_over_one_the_update_paused_goes_on_with_its_wait(caretaker_workspace: Path) -> None:
    store = CaretakerStateStore(repo_root=caretaker_workspace)
    service = _service(caretaker_workspace)
    paused_id, taking_over_id = str(RunId.generate()), str(RunId.generate())
    began = service.clock.now() - timedelta(hours=2)
    close = began + timedelta(hours=3)
    paused_wait = UpdateWait(run_id=NonEmptyStr(paused_id), started_at=began, quiet_hours_close=close)
    store.update(lambda state: state.model_copy_update(to_update(state.field_ref().update_wait, paused_wait)))

    night = wait_for_tonights_update(
        caretaker_workspace, service, store, {RUN_ID_ENV: taking_over_id, RESUMES_RUN_ID_ENV: paused_id}
    )

    assert store.read().update_wait == UpdateWait(
        run_id=NonEmptyStr(taking_over_id), started_at=began, quiet_hours_close=close
    )
    assert night.harden_until is not None and night.harden_until >= close + timedelta(hours=2)
    # A check that takes over none waits afresh, under its own run.
    fresh_id = str(RunId.generate())
    wait_for_tonights_update(caretaker_workspace, service, store, {RUN_ID_ENV: fresh_id})
    fresh = store.read().update_wait
    assert fresh is not None and fresh.run_id == fresh_id and fresh.started_at > began
