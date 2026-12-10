from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

from caretaker.testing import write_ticket
from caretaker.tickets import TicketKind
from caretaker.tickets import find_leftover_reports
from caretaker.tickets import find_stale_tickets

_NOW = datetime.now(tz=timezone.utc)
_TWO_DAYS_AGO = _NOW - timedelta(days=2)


def test_open_tickets_left_alone_for_a_day_are_found_with_what_they_are_for(tmp_path: Path) -> None:
    tickets = tmp_path / "data" / ".tickets"
    write_ticket(tickets, "wor-a1", "editing service notes", "in_progress", _TWO_DAYS_AGO, "assignee: chat-1\n", "")
    write_ticket(tickets, "wor-a2", "crystallize habit-tracker", "in_progress", _TWO_DAYS_AGO, "", "")
    write_ticket(tickets, "wor-a3", "update app:news", "in_progress", _TWO_DAYS_AGO, "", "Worker: update-news")
    write_ticket(tickets, "wor-a4", "updating workspace", "in_progress", _TWO_DAYS_AGO, "", "")
    write_ticket(tickets, "wor-a4u", "update-self", "in_progress", _TWO_DAYS_AGO, "", "")
    write_ticket(tickets, "wor-a4w", "migrate-workspace", "in_progress", _TWO_DAYS_AGO, "", "")
    write_ticket(tickets, "wor-a5", "pr-review tests fail", "open", _TWO_DAYS_AGO, "agent: chat-2\n", "Root cause...")
    # Left out: a step, a closed ticket, and one changed within the day.
    write_ticket(tickets, "wor-step-a6", "Read the logs", "open", _TWO_DAYS_AGO, "step: true\n", "")
    write_ticket(tickets, "wor-a7", "Old work", "closed", _TWO_DAYS_AGO, "", "")
    write_ticket(tickets, "wor-a8", "Fresh work", "open", _NOW - timedelta(hours=2), "", "")

    found = find_stale_tickets(tickets, _NOW)

    assert [(ticket.ticket_id, ticket.kind, ticket.worker_name) for ticket in found] == [
        ("wor-a1", TicketKind.EDITING_LEASE, None),
        ("wor-a2", TicketKind.PASS, "crystallize-habit-tracker"),
        ("wor-a3", TicketKind.PASS, "update-news"),
        ("wor-a4", TicketKind.PASS, None),
        ("wor-a4u", TicketKind.PASS, "update-self"),
        ("wor-a4w", TicketKind.PASS, "migrate-workspace"),
        ("wor-a5", TicketKind.OTHER, None),
    ]
    assert (found[0].holder, found[6].creator) == ("chat-1", "chat-2")
    assert find_stale_tickets(tmp_path / "missing", _NOW) == ()


def test_report_files_in_flows_scratch_folders_are_found_and_pass_reports_are_not(tmp_path: Path) -> None:
    tasks = tmp_path / "data" / ".tasks"
    for relative in (
        "update-self/pending-built-in-report.md",
        "upstream-reports/report-1.txt",
        "harden/update-news/reports/consumed/x-done.md",
        "harden/update-news/report.md",
        "run-in-background/20261210T180652Z-ce935e/report.json",
        "update-self/skill-at-target/.agents/skills/update-self/references/worker/report.md",
        "update-self/task.md",
    ):
        path = tasks / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("text\n")

    found = find_leftover_reports(tmp_path)

    assert sorted(report.path for report in found) == [
        "data/.tasks/update-self/pending-built-in-report.md",
        "data/.tasks/upstream-reports/report-1.txt",
    ]
