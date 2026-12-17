from __future__ import annotations

from migrate_workspace_skill import scheduled_jobs


def test_parse_cron_entries_keeps_paused_lines_and_skips_environment_lines() -> None:
    running = "* * * * *   root   /home/user/workspace/system/scripts/run_job.sh news --every 1d"
    paused = "30 9 * * 1   root   /home/user/workspace/system/scripts/weekly.sh"
    text = f"PATH=/usr/bin:/bin\n{running}\n# {paused}\n\n"
    entries = scheduled_jobs.parse_cron_entries("news", text)
    # A commented-out line is a paused job, not an absent one.
    assert [(entry.line, entry.is_commented) for entry in entries] == [
        (running, False),
        (paused, True),
    ]
    assert all(entry.job_name == "news" for entry in entries)
