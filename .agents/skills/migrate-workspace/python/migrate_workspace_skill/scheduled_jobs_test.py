from __future__ import annotations

from migrate_workspace_skill import scheduled_jobs


def test_parse_cron_entries_rewrites_paths_and_keeps_paused_lines() -> None:
    text = (
        "PATH=/usr/bin:/bin\n"
        "* * * * *   root   /mngr/code/scripts/with_agent_env.sh "
        "/mngr/code/scripts/run_job.sh news --every 1d >> /var/log/supervisor/news.log 2>&1\n"
        "# 30 9 * * 1   root   /mngr/code/scripts/weekly.sh\n"
        "\n"
    )
    entries = scheduled_jobs.parse_cron_entries("news", text)
    assert len(entries) == 2
    assert "/home/user/workspace/system/scripts/run_job.sh" in entries[0].rewritten
    assert not entries[0].is_commented
    # A commented-out line is a paused job, not an absent one.
    assert entries[1].is_commented
    assert "/home/user/workspace/system/scripts/weekly.sh" in entries[1].rewritten
    assert all(entry.job_name == "news" for entry in entries)
