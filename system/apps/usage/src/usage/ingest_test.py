import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from loguru import logger
from pydantic import Field

from usage import ingest, store
from usage.ingest import Ingestor
from usage.tail import MAX_READ_BYTES, load_cursor

_MAIN = "agent-aa0f84e56e50410ebe0db26f1c29cc41"
_HELPER = "agent-03be89f618de4736b96eba04852584b9"
_CARETAKER = "agent-7ab8e726b414449ab2421d144b1507fc"
_REMOVED = "agent-4ffecd6e0ce44787b3521ebbc13c7971"
_PLAN = "1049c63f75654531b7680a6cf95076bb"
_TRANSCRIPT = "events/claude/common_transcript/events.jsonl"
# Replies and tokens (prompt + completion) in each fixture transcript, counted with jq over the fixture files: the
# distinct response ids (else event ids) of agent steps with metrics, and the sum of their prompt and completion tokens.
_EXPECTED = {
    _MAIN: (18, 1044502),
    _HELPER: (13, 724761),
    _CARETAKER: (3, 113860),
    _REMOVED: (24, 1454618),
}


def _ingestor(
    connection: sqlite3.Connection,
    mngr_root: Path,
    call_dir: Path,
    now: float = 1797300000.0,
    config_roots: tuple[Path, ...] = (),
) -> Ingestor:
    # No account folders by default: a test must never read the machine's real helper files.
    return Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: now,
        config_roots=config_roots,
    )


def _per_agent(connection: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    return {
        row["agent_id"]: (row["n"], row["tokens"])
        for row in connection.execute(
            "SELECT agent_id, COUNT(*) AS n, SUM(input_uncached + cache_read + cache_write + output) AS tokens "
            "FROM usage WHERE source = 'agent' GROUP BY agent_id"
        )
    }


def _reply_line(message_id: str, prompt: int = 500, output: int = 20) -> str:
    return json.dumps(
        {
            "type": "step",
            "event_id": f"{message_id}-assistant",
            "timestamp": "2026-12-14T20:00:00.000Z",
            "source": "agent",
            "llm_call_count": 1,
            "model_name": "claude-opus-5-5",
            "metrics": {
                "prompt_tokens": prompt,
                "completion_tokens": output,
                "cached_tokens": 0,
                "extra": {},
            },
            "extra": {"message_id": message_id},
        }
    )


def test_every_counted_reply_of_live_and_removed_agents_is_stored_once(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)

    first = ingestor.tick()
    second = ingestor.tick()

    assert _per_agent(connection) == _EXPECTED
    assert first.rows_added == sum(n for n, _ in _EXPECTED.values())
    assert (second.rows_added, second.files_read) == (0, 0)
    kinds = dict(connection.execute("SELECT agent_id, kind FROM agents").fetchall())
    assert kinds == {
        _MAIN: "chat",
        _HELPER: "helper",
        _CARETAKER: "caretaker",
        _REMOVED: "chat",
    }


def test_a_fresh_ingest_over_the_same_store_adds_nothing(
    connection: sqlite3.Connection, db_file: Path, mngr_root: Path, call_dir: Path
) -> None:
    _ingestor(connection, mngr_root, call_dir).tick()
    connection.execute("DELETE FROM cursor")

    again = _ingestor(store.connect_writer(db_file), mngr_root, call_dir).tick()

    assert again.rows_added == 0
    assert _per_agent(connection) == _EXPECTED


def test_a_restart_resumes_from_the_stored_offsets_without_rereading_old_lines(
    db_file: Path, mngr_root: Path, call_dir: Path
) -> None:
    first = store.connect_writer(db_file)
    _ingestor(first, mngr_root, call_dir).tick()
    first.close()
    transcript = mngr_root / "agents" / _MAIN / _TRANSCRIPT
    size_before = transcript.stat().st_size
    with transcript.open("a") as handle:
        handle.write(_reply_line("msg_after_restart") + "\n")
    restarted = store.connect_writer(db_file)

    stats = _ingestor(restarted, mngr_root, call_dir).tick()

    # Only the one appended line is read: the file's earlier lines stay behind its stored offset.
    assert (stats.files_read, stats.lines_read, stats.rows_added) == (1, 1, 1)
    cursor = load_cursor(restarted, transcript)
    assert (
        cursor is not None
        and cursor.byte_offset == transcript.stat().st_size > size_before
    )
    assert _per_agent(restarted)[_MAIN][0] == _EXPECTED[_MAIN][0] + 1


def test_a_half_written_line_waits_for_its_newline(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    transcript = mngr_root / "agents" / _HELPER / _TRANSCRIPT
    line = _reply_line("msg_partial")
    with transcript.open("a") as handle:
        handle.write(line[:40])

    partial = ingestor.tick()
    with transcript.open("a") as handle:
        handle.write(line[40:] + "\n")
    whole = ingestor.tick()

    assert (partial.rows_added, partial.lines_skipped) == (0, 0)
    assert whole.rows_added == 1


def test_a_rewritten_or_truncated_file_is_read_again_without_duplicates(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    transcript = mngr_root / "agents" / _HELPER / _TRANSCRIPT
    original = transcript.read_bytes()
    replacement = transcript.with_suffix(".new")
    replacement.write_bytes(original + (_reply_line("msg_new") + "\n").encode())
    replacement.replace(transcript)

    rewritten = ingestor.tick()
    transcript.write_bytes(original[: original.index(b"\n") + 1])
    truncated = ingestor.tick()

    assert rewritten.rows_added == 1
    assert truncated.rows_added == 0
    assert _per_agent(connection)[_HELPER][0] == _EXPECTED[_HELPER][0] + 1


def test_an_agent_removed_between_ticks_is_read_from_its_saved_copy_without_double_counting(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    live = mngr_root / "agents" / _HELPER
    saved = mngr_root / "preserved" / f"update-usage-meter--{_HELPER}"
    saved.mkdir()
    shutil.copytree(live / "events", saved / "events")
    labels = json.loads((live / "data.json").read_text())["labels"]
    (saved / "manifest.json").write_text(
        json.dumps(
            {
                "preserved_at": "2026-12-14T23:59:00Z",
                "identity": {
                    "agent_id": _HELPER,
                    "agent_name": "update-usage-meter",
                    "agent_type": "claude",
                    "labels": labels,
                },
            }
        )
    )
    shutil.rmtree(live)

    stats = ingestor.tick()

    assert stats.rows_added == 0
    assert _per_agent(connection)[_HELPER] == _EXPECTED[_HELPER]
    row = connection.execute(
        "SELECT kind, removed_at, source_path FROM agents WHERE agent_id = ?",
        (_HELPER,),
    ).fetchone()
    assert (row["kind"], row["removed_at"], row["source_path"]) == (
        "helper",
        "2026-12-14T23:59:00Z",
        str(saved),
    )


def test_a_malformed_line_is_skipped_and_counted(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    with (mngr_root / "agents" / _HELPER / _TRANSCRIPT).open("a") as handle:
        handle.write("{not json\n")

    stats = _ingestor(connection, mngr_root, call_dir).tick()

    assert stats.lines_skipped == 1
    assert store.read_health(connection)["skipped_lines"] == 1
    assert _per_agent(connection) == _EXPECTED


def _call_line(call_id: str, **overrides: object) -> str:
    record: dict[str, object] = {
        "v": 1,
        "call_id": call_id,
        "started_at": "2026-12-14T21:00:00.000Z",
        "ended_at": "2026-12-14T21:00:03.000Z",
        "caller": "routine:inbox-digest",
        "account_id": "acct-1",
        "provider": "anthropic",
        "billing": "subscription",
        "model": "claude-haiku-4-5",
        "kind": "complete",
        "outcome": "ok",
        "usage": {"input_uncached": 10, "cache_read": 5, "cache_write": 0, "output": 7},
        "cost_usd": None,
        "error_class": None,
    }
    record.update(overrides)
    return json.dumps(record)


def test_calls_from_code_are_stored_once_by_call_id_with_failures_too(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    lines = [
        _call_line("c1"),
        _call_line("c2", outcome="error", error_class="ProviderCallError", usage=None),
        _call_line("c1"),
        "garbage",
    ]
    (call_dir / "2026-12-14.jsonl").write_text("\n".join(lines) + "\n")
    ingestor = _ingestor(connection, mngr_root, call_dir)

    stats = ingestor.tick()
    ingestor.tick()

    rows = connection.execute(
        "SELECT call_id, caller, outcome, output, raw_json FROM usage WHERE source = 'call' ORDER BY call_id"
    ).fetchall()
    assert [(r["call_id"], r["caller"], r["outcome"], r["output"]) for r in rows] == [
        ("c1", "routine:inbox-digest", "ok", 7),
        ("c2", "routine:inbox-digest", "error", None),
    ]
    assert json.loads(rows[0]["raw_json"])["call_id"] == "c1"
    assert stats.lines_skipped == 1


def test_out_of_range_values_in_a_transcript_and_the_call_log_are_read_as_missing(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    with (mngr_root / "agents" / _HELPER / _TRANSCRIPT).open("a") as handle:
        handle.write(_reply_line("msg_huge_50177", prompt=10**30, output=12) + "\n")
    (call_dir / "2026-12-14.jsonl").write_text(
        _call_line(
            "c-huge-50177",
            started_at="0001-01-01T00:00:00+01:00",
            usage={
                "input_uncached": 1e30,
                "cache_read": 1,
                "cache_write": 0,
                "output": 3,
            },
            cost_usd=1e400,
        )
        + "\n"
    )

    stats = _ingestor(connection, mngr_root, call_dir).tick()

    reply = connection.execute(
        "SELECT input_uncached, output FROM usage WHERE source_key = ?",
        (f"{_HELPER}:msg_huge_50177",),
    ).fetchone()
    call = connection.execute(
        "SELECT input_uncached, output, cost_usd, ts_estimated FROM usage WHERE call_id = 'c-huge-50177'"
    ).fetchone()
    assert (reply["input_uncached"], reply["output"]) == (None, 12)
    assert tuple(call) == (None, 3, None, 1)
    assert stats.rows_added == sum(n for n, _ in _EXPECTED.values()) + 2


def test_a_source_that_cannot_be_read_stops_only_itself_on_every_tick(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    # The first agent's second transcript is a folder, so opening it fails every time; the other sources come after it.
    (
        mngr_root / "agents" / _HELPER / "events/other/common_transcript/events.jsonl"
    ).mkdir(parents=True)
    (call_dir / "2026-12-14.jsonl").write_text(
        _call_line("c-after-broken-61094") + "\n"
    )
    ingestor = _ingestor(connection, mngr_root, call_dir)

    first = ingestor.tick()
    second = ingestor.tick()

    assert _per_agent(connection) == _EXPECTED
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM usage WHERE call_id = 'c-after-broken-61094'"
        ).fetchone()[0]
        == 1
    )
    assert (first.files_failed, second.files_failed) == (1, 1)


def test_a_call_lines_kept_raw_record_holds_only_the_call_logs_known_fields(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    (call_dir / "2026-12-14.jsonl").write_text(
        _call_line("c-extra-48120", prompt="text that is never logged 48120") + "\n"
    )

    _ingestor(connection, mngr_root, call_dir).tick()

    raw = connection.execute(
        "SELECT raw_json FROM usage WHERE call_id = 'c-extra-48120'"
    ).fetchone()[0]
    assert "48120" not in raw.replace("c-extra-48120", "")
    assert json.loads(raw)["caller"] == "routine:inbox-digest"


def test_limit_readings_are_stored_only_when_they_change(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    state = mngr_root / "agents" / _MAIN / "usage_state.json"
    other = mngr_root / "agents" / _CARETAKER / "usage_state.json"
    # The Caretaker's file is older and stale: it must not cover Main's fresher reading.
    os.utime(other, (1797200000, 1797200000))

    def write(pct: float, mtime: float) -> None:
        state.write_text(
            json.dumps(
                {
                    "limits": [
                        {"key": "seven_day", "used_pct": pct, "resets_at": 1797566400}
                    ]
                }
            )
        )
        os.utime(state, (mtime, mtime))

    write(6, 1797290000)
    ingestor.tick()
    write(6, 1797290100)
    ingestor.tick()
    write(9, 1797290200)
    ingestor.tick()

    readings = connection.execute(
        "SELECT key, used_pct, observed_at, agent_id FROM limit_reading ORDER BY observed_at"
    ).fetchall()
    assert [(r["key"], r["used_pct"], r["observed_at"]) for r in readings] == [
        ("seven_day", 3.0, 1797200000.0),
        ("seven_day", 6.0, 1797290000.0),
        ("seven_day", 9.0, 1797290200.0),
    ]


def test_without_any_usage_file_no_reading_is_stored(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    for path in mngr_root.glob("agents/*/usage_state.json"):
        path.unlink()

    _ingestor(connection, mngr_root, call_dir).tick()

    assert connection.execute("SELECT COUNT(*) FROM limit_reading").fetchone()[0] == 0


def test_a_codex_agents_limits_are_read_from_its_plugin_home_and_dated_by_observed_at(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    agent = mngr_root / "agents" / _MAIN
    (agent / "usage_state.json").unlink()
    codex = agent / "plugin" / "codex" / "home" / "usage_state.json"
    codex.parent.mkdir(parents=True)
    codex.write_text(
        json.dumps(
            {
                "observed_at": 1797295000,
                "limits": [
                    {"key": "30_day", "used_pct": 12.5, "resets_at": 1799000000}
                ],
            }
        )
    )
    os.utime(codex, (1797299000, 1797299000))

    _ingestor(connection, mngr_root, call_dir).tick()

    readings = connection.execute(
        "SELECT key, used_pct, observed_at, agent_id FROM limit_reading WHERE key = '30_day'"
    ).fetchall()
    assert [(r["used_pct"], r["observed_at"], r["agent_id"]) for r in readings] == [
        (12.5, 1797295000.0, _MAIN)
    ]


def test_the_agent_roots_usage_file_is_read_before_the_codex_one(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    agent = mngr_root / "agents" / _MAIN
    codex = agent / "plugin" / "codex" / "home" / "usage_state.json"
    codex.parent.mkdir(parents=True)
    codex.write_text(
        json.dumps(
            {"limits": [{"key": "30_day", "used_pct": 50, "resets_at": 1799000000}]}
        )
    )

    _ingestor(connection, mngr_root, call_dir).tick()

    assert (
        connection.execute(
            "SELECT COUNT(*) FROM limit_reading WHERE key = '30_day'"
        ).fetchone()[0]
        == 0
    )


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _history(*moves: tuple[str, float | None]) -> str:
    return json.dumps(
        {
            "history": [
                {"account_id": a, "session_cost_usd": 0.0, "started_at": t}
                for a, t in moves
            ]
        }
    )


def _accounts_by_ts(
    connection: sqlite3.Connection, agent_id: str
) -> list[tuple[str, str]]:
    return [
        (row["ts"], row["account_id"])
        for row in connection.execute(
            "SELECT ts, account_id FROM usage WHERE source = 'agent' AND agent_id = ? ORDER BY ts, id",
            (agent_id,),
        )
    ]


def test_stored_replies_are_refiled_under_the_account_they_were_sent_on_when_the_history_appears(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    before = _accounts_by_ts(connection, _MAIN)
    assert {account for _, account in before} == {_PLAN}
    times = sorted({ts for ts, _ in before})
    switch, back = times[len(times) // 3], times[2 * len(times) // 3]
    (mngr_root / "agents" / _MAIN / "usage_cost_baseline.json").write_text(
        _history((_PLAN, None), ("acct-key", _epoch(switch)), (_PLAN, _epoch(back)))
    )

    ingestor.tick()

    after = _accounts_by_ts(connection, _MAIN)
    assert len(after) == len(before)
    assert all(
        account == ("acct-key" if switch <= ts < back else _PLAN)
        for ts, account in after
    )
    assert {account for _, account in after} == {_PLAN, "acct-key"}
    # Other agents keep their account.
    assert {account for _, account in _accounts_by_ts(connection, _CARETAKER)} == {
        _PLAN
    }


def test_a_codex_agents_history_files_new_replies_as_they_arrive(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    history = (
        mngr_root
        / "agents"
        / _MAIN
        / "plugin"
        / "codex"
        / "home"
        / "usage_cost_baseline.json"
    )
    history.parent.mkdir(parents=True)
    history.write_text(_history((_PLAN, None), ("acct-key", 0.0)))

    _ingestor(connection, mngr_root, call_dir).tick()

    assert {account for _, account in _accounts_by_ts(connection, _MAIN)} == {
        "acct-key"
    }


def test_old_raw_records_are_dropped_but_their_source_pointer_stays(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    _ingestor(connection, mngr_root, call_dir, now=1797300000.0).tick()

    _ingestor(connection, mngr_root, call_dir, now=1797300000.0 + 91 * 86400).tick()

    assert (
        connection.execute(
            "SELECT COUNT(*) FROM usage WHERE raw_json IS NOT NULL"
        ).fetchone()[0]
        == 0
    )
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM usage WHERE raw_ref IS NULL"
        ).fetchone()[0]
        == 0
    )


def test_the_hourly_raw_record_pass_reads_only_rows_new_to_it(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    clock = [1797300000.0 + 91 * 86400]
    ingestor = _clocked_ingestor(connection, mngr_root, call_dir, clock)
    ingestor.tick()
    # A row the first pass already cleared, given its raw copy back behind the pass's back: a later pass that read
    # every old row again would clear it again.
    connection.execute(
        "UPDATE usage SET raw_json = '{}' WHERE id = (SELECT MIN(id) FROM usage)"
    )
    # A reply read late (a removed agent's copy, say) whose time is older than the first pass's cutoff.
    late = mngr_root / "agents" / _HELPER / "events/late/common_transcript/events.jsonl"
    late.parent.mkdir(parents=True)
    late.write_text(_reply_line("msg_read_late_52274") + "\n")
    clock[0] += 61
    ingestor.tick()

    clock[0] += ingest.RETENTION_EVERY_SECONDS
    ingestor.tick()

    kept = connection.execute(
        "SELECT COUNT(*) FROM usage WHERE raw_json IS NOT NULL"
    ).fetchone()[0]
    late_raw = connection.execute(
        "SELECT raw_json FROM usage WHERE source_key = ?",
        (f"{_HELPER}:msg_read_late_52274",),
    ).fetchone()[0]
    assert (kept, late_raw) == (1, None)


def test_an_idle_tick_lists_no_live_folders_and_a_finished_removed_agent_is_left_alone(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path, tmp_path: Path
) -> None:
    # A live agent with no transcript yet, and an account folder a removed agent's helpers are searched for in.
    newcomer = mngr_root / "agents" / "agent-5b0c2d8e9f1a4b3c8d7e6f5a4b3c2d1e"
    newcomer.mkdir()
    (newcomer / "data.json").write_text(
        json.dumps({"name": "new-chat-31877", "type": "claude", "labels": {}})
    )
    (mngr_root / "preserved" / f"Chat-1--{_REMOVED}" / "claude_session_id").write_text(
        "cccccccc-0000-0000-0000-000000000003"
    )
    (tmp_path / "account" / "projects").mkdir(parents=True)
    clock = [1797300000.0]
    ingestor = _clocked_ingestor(
        connection, mngr_root, call_dir, clock, (tmp_path / "account",)
    )
    live_transcripts = len(list(mngr_root.glob(f"agents/*/{_TRANSCRIPT}")))

    first = ingestor.tick()
    idle = ingestor.tick()
    still_idle = ingestor.tick()
    clock[0] += 61
    a_minute_later = ingestor.tick()

    # Each agent's transcript and helper folders, the newcomer's and the removed agent's included.
    assert first.folder_listings == 2 * 5
    # The removed agent is listed afresh and found to hold nothing new, which finishes it; the live ones are cached.
    assert (idle.folder_listings, idle.files_checked, idle.files_read) == (
        2,
        live_transcripts + 1,
        0,
    )
    assert (still_idle.folder_listings, still_idle.files_checked) == (
        0,
        live_transcripts,
    )
    # Once a minute each live agent's folders are listed again, found or not; the finished removed agent's are not.
    assert (a_minute_later.folder_listings, a_minute_later.files_checked) == (
        2 * 4,
        live_transcripts,
    )


def _clocked_ingestor(
    connection: sqlite3.Connection,
    mngr_root: Path,
    call_dir: Path,
    clock: list[float],
    config_roots: tuple[Path, ...] = (),
) -> Ingestor:
    return Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: clock[0],
        config_roots=config_roots,
    )


def _preserve(mngr_root: Path, agent_id: str, name: str) -> Path:
    """Do what mngr does when an agent is removed, all at once: copy its folder's history, write its manifest."""
    live = mngr_root / "agents" / agent_id
    saved = mngr_root / "preserved" / f"{name}--{agent_id}"
    saved.mkdir(exist_ok=True)
    shutil.copytree(live / "events", saved / "events", dirs_exist_ok=True)
    labels = json.loads((live / "data.json").read_text())["labels"]
    (saved / "manifest.json").write_text(
        json.dumps(
            {
                "preserved_at": "2026-12-14T23:59:00Z",
                "identity": {
                    "agent_id": agent_id,
                    "agent_name": name,
                    "agent_type": "claude",
                    "labels": labels,
                },
            }
        )
    )
    shutil.rmtree(live)
    return saved


def _replies_of(connection: sqlite3.Connection, agent_id: str) -> int:
    return connection.execute(
        "SELECT COUNT(*) FROM usage WHERE source = 'agent' AND agent_id = ?",
        (agent_id,),
    ).fetchone()[0]


def test_an_agent_still_being_preserved_is_not_finished_before_its_copy_is_complete(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    clock = [1797300000.0]
    ingestor = _clocked_ingestor(connection, mngr_root, call_dir, clock)
    ingestor.tick()
    # mngr has made the saved folder but copied nothing into it yet, and the live folder is still there.
    (mngr_root / "preserved" / f"update-usage-meter--{_HELPER}").mkdir()
    ingestor.tick()
    # The agent's last reply lands after that tick, and then the copy completes and the live folder goes, within the
    # minute a listing is kept for.
    with (mngr_root / "agents" / _HELPER / _TRANSCRIPT).open("a") as handle:
        handle.write(_reply_line("msg_last_words_28461") + "\n")
    _preserve(mngr_root, _HELPER, "update-usage-meter")

    ingestor.tick()

    assert _replies_of(connection, _HELPER) == _EXPECTED[_HELPER][0] + 1


def test_a_removed_agent_whose_transcript_failed_to_read_is_read_once_it_can_be(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path, tmp_path: Path
) -> None:
    clock = [1797300000.0]
    ingestor = _clocked_ingestor(connection, mngr_root, call_dir, clock)
    ingestor.tick()
    saved = _preserve(mngr_root, _HELPER, "update-usage-meter")
    # The saved transcript cannot be read for now: it points at a file that is not there yet.
    transcript = saved / _TRANSCRIPT
    real = tmp_path / "events-elsewhere-63810.jsonl"
    transcript.rename(real)
    with real.open("a") as handle:
        handle.write(_reply_line("msg_after_the_error_63810") + "\n")
    hidden = real.with_name("hidden-63810.jsonl")
    real.rename(hidden)
    transcript.symlink_to(real)

    failed = ingestor.tick()
    hidden.rename(real)
    ingestor.tick()

    assert failed.files_failed == 1
    assert _replies_of(connection, _HELPER) == _EXPECTED[_HELPER][0] + 1


def test_a_finished_removed_agent_whose_files_change_is_read_again_within_a_few_minutes(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    clock = [1797300000.0]
    ingestor = _clocked_ingestor(connection, mngr_root, call_dir, clock)
    transcript = mngr_root / "preserved" / f"Chat-1--{_REMOVED}" / _TRANSCRIPT
    ingestor.tick()
    ingestor.tick()
    with transcript.open("a") as handle:
        handle.write(_reply_line("msg_late_copy_71925") + "\n")

    soon = ingestor.tick()
    clock[0] += ingest.FINISHED_RECHECK_SECONDS
    later = ingestor.tick()

    assert (soon.rows_added, later.rows_added) == (0, 1)
    assert _replies_of(connection, _REMOVED) == _EXPECTED[_REMOVED][0] + 1


def test_a_new_transcript_of_a_live_agent_is_found_within_a_minute(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    newcomer = mngr_root / "agents" / "agent-6c1d3e9f0a2b4c5d9e8f7a6b5c4d3e2f"
    newcomer.mkdir()
    (newcomer / "data.json").write_text(
        json.dumps({"name": "new-chat-90412", "type": "claude", "labels": {}})
    )
    clock = [1797300000.0]
    ingestor = Ingestor(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        clock=lambda: clock[0],
        config_roots=(),
    )
    ingestor.tick()
    transcript = newcomer / _TRANSCRIPT
    transcript.parent.mkdir(parents=True)
    transcript.write_text(_reply_line("msg_newcomer_90412") + "\n")

    soon = ingestor.tick()
    clock[0] += 61
    later = ingestor.tick()

    assert (soon.rows_added, later.rows_added) == (0, 1)


def _helper_line(message_id: str, output: int, uuid: str) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "uuid": uuid,
            "isSidechain": True,
            "agentId": "ab6c3bcf70bf9b471",
            "timestamp": "2026-12-14T20:01:00.000Z",
            "message": {
                "id": message_id,
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": "never stored"}],
                "usage": {
                    "input_tokens": 2,
                    "cache_creation_input_tokens": 100,
                    "cache_read_input_tokens": 1000,
                    "output_tokens": output,
                },
            },
        }
    )


def _helper_file(mngr_root: Path, tmp_path: Path, session: str) -> tuple[Path, Path]:
    (mngr_root / "agents" / _MAIN / "claude_session_id").write_text(session)
    account = tmp_path / "account"
    folder = account / "projects" / "-work" / session / "subagents"
    folder.mkdir(parents=True)
    return account, folder / "agent-ab6c3bcf70bf9b471.jsonl"


def test_a_chats_helper_replies_are_counted_once_per_response_and_keep_no_text(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path, tmp_path: Path
) -> None:
    account, file = _helper_file(
        mngr_root, tmp_path, "aaaaaaaa-0000-0000-0000-000000000001"
    )
    # Two lines of one response (one per content block), then a second response.
    lines = [
        _helper_line("msg_1", 30, "u1"),
        _helper_line("msg_1", 30, "u2"),
        _helper_line("msg_2", 5, "u3"),
    ]
    file.write_text("\n".join(lines) + "\n")
    ingestor = _ingestor(connection, mngr_root, call_dir, config_roots=(account,))

    ingestor.tick()
    second = ingestor.tick()

    rows = connection.execute(
        "SELECT input_uncached, cache_write, cache_read, output, raw_json FROM usage "
        "WHERE agent_id = ? AND sidechain = 1 ORDER BY output",
        (_MAIN,),
    ).fetchall()
    assert [
        (r["input_uncached"], r["cache_write"], r["cache_read"], r["output"])
        for r in rows
    ] == [
        (2, 100, 1000, 5),
        (2, 100, 1000, 30),
    ]
    assert all("never stored" not in r["raw_json"] for r in rows)
    assert second.rows_added == 0


def test_a_later_step_of_a_main_reply_replaces_an_earlier_one_and_one_without_usage_keeps_it(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    transcript = mngr_root / "agents" / _HELPER / _TRANSCRIPT
    with transcript.open("a") as handle:
        handle.write(_reply_line("msg_split_reply_36114", prompt=500, output=20) + "\n")
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    without_usage = json.loads(_reply_line("msg_split_reply_36114"))
    without_usage["metrics"] = {"extra": {}}
    with transcript.open("a") as handle:
        handle.write(_reply_line("msg_split_reply_36114", prompt=500, output=75) + "\n")
        handle.write(json.dumps(without_usage) + "\n")

    stats = ingestor.tick()

    rows = connection.execute(
        "SELECT input_uncached, output FROM usage WHERE source_key = ?",
        (f"{_HELPER}:msg_split_reply_36114",),
    ).fetchall()
    assert [(row["input_uncached"], row["output"]) for row in rows] == [(500, 75)]
    assert stats.rows_added == 0


def test_a_later_line_of_a_helper_reply_replaces_an_earlier_one(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path, tmp_path: Path
) -> None:
    account, file = _helper_file(
        mngr_root, tmp_path, "aaaaaaaa-0000-0000-0000-000000000002"
    )
    file.write_text(_helper_line("msg_1", 3, "u1") + "\n")
    ingestor = _ingestor(connection, mngr_root, call_dir, config_roots=(account,))
    ingestor.tick()
    with file.open("a") as handle:
        handle.write(_helper_line("msg_1", 90, "u2") + "\n")

    ingestor.tick()

    assert [
        row["output"]
        for row in connection.execute("SELECT output FROM usage WHERE sidechain = 1")
    ] == [90]


def test_a_line_longer_than_one_read_is_skipped_and_counted_and_reading_goes_on(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    transcript = mngr_root / "agents" / _HELPER / _TRANSCRIPT
    huge = json.dumps(
        {"type": "step", "source": "user", "message": "x" * (MAX_READ_BYTES + 4096)}
    )
    with transcript.open("a") as handle:
        handle.write(huge + "\n" + _reply_line("msg_after_huge_line_73921") + "\n")

    first = ingestor.tick()
    second = ingestor.tick()
    third = ingestor.tick()

    assert (
        first.rows_added + second.rows_added,
        first.lines_skipped + second.lines_skipped,
    ) == (1, 1)
    assert (third.rows_added, third.lines_skipped, third.files_read) == (0, 0, 0)
    assert store.read_health(connection)["skipped_lines"] == 1
    assert _per_agent(connection)[_HELPER][0] == _EXPECTED[_HELPER][0] + 1


def test_a_long_line_still_being_written_holds_the_cursor_until_its_newline(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _ingestor(connection, mngr_root, call_dir)
    ingestor.tick()
    transcript = mngr_root / "agents" / _HELPER / _TRANSCRIPT
    with transcript.open("a") as handle:
        handle.write('{"type": "step", "message": "' + "y" * (MAX_READ_BYTES + 512))

    unfinished = ingestor.tick()
    with transcript.open("a") as handle:
        handle.write('"}\n' + _reply_line("msg_after_long_line_51830") + "\n")
    finished = ingestor.tick()
    after = ingestor.tick()

    assert (unfinished.rows_added, unfinished.lines_skipped) == (0, 0)
    assert (
        finished.rows_added + after.rows_added,
        finished.lines_skipped + after.lines_skipped,
    ) == (1, 1)


class _IngestorWithABug(Ingestor):
    """An ingest whose tick fails, in a way nothing expects, until ``failures_left`` runs out; then it reads."""

    failures_left: int = 10**6
    attempts: int = 0
    attempts_to_note: int = 3
    noted: threading.Event = Field(default_factory=threading.Event)

    def tick(self) -> ingest.TickStats:
        self.attempts += 1
        if self.attempts >= self.attempts_to_note:
            self.noted.set()
        if self.failures_left > 0:
            self.failures_left -= 1
            raise LookupError("a bug the loop does not handle 40213")
        return super().tick()


def _run_thread(
    ingestor: Ingestor, status: ingest.IngestStatus
) -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(
        target=ingest.run_ingest_thread,
        args=(ingestor, lambda: ingestor, stop, 0.001, 0.004, status),
    )
    thread.start()
    return thread, stop


def test_a_failure_that_repeats_on_every_tick_is_logged_shown_and_retried_without_ending_the_thread(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path, tmp_path: Path
) -> None:
    log_file = tmp_path / "ingest.log"
    sink = logger.add(log_file, level="ERROR")
    ingestor = _IngestorWithABug(
        connection=connection, mngr_root=mngr_root, call_dir=call_dir, config_roots=()
    )
    status = ingest.IngestStatus()

    thread, stop = _run_thread(ingestor, status)
    is_retried = ingestor.noted.wait(timeout=30)
    is_alive = thread.is_alive()
    stop.set()
    thread.join(timeout=30)
    logger.remove(sink)

    assert is_retried and is_alive and not thread.is_alive()
    assert (
        status.stopped_reason() == "LookupError: a bug the loop does not handle 40213"
    )
    logged = log_file.read_text()
    assert (
        "ingest failed; retrying" in logged
        and "a bug the loop does not handle 40213" in logged
    )


def test_a_tick_that_reads_again_after_failures_clears_the_reason(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    ingestor = _IngestorWithABug(
        connection=connection,
        mngr_root=mngr_root,
        call_dir=call_dir,
        config_roots=(),
        failures_left=2,
    )
    status = ingest.IngestStatus()

    thread, stop = _run_thread(ingestor, status)
    is_read = ingestor.noted.wait(timeout=30)
    stop.set()
    thread.join(timeout=30)

    assert is_read and status.stopped_reason() is None
    assert _per_agent(connection) == _EXPECTED


def test_the_wait_between_failed_attempts_doubles_up_to_its_limit() -> None:
    assert [
        ingest.retry_delay(failures, 10.0, 300.0) for failures in (1, 2, 3, 5, 6, 40)
    ] == [
        10.0,
        20.0,
        40.0,
        160.0,
        300.0,
        300.0,
    ]


def test_a_store_from_a_newer_version_is_shown_as_the_reason_and_not_opened(
    db_file: Path,
) -> None:
    store.connect_writer(db_file).execute("PRAGMA user_version = 99").connection.close()
    status = ingest.IngestStatus()

    opened = ingest.open_ingestor_or_record_failure(
        lambda: Ingestor(
            connection=store.connect_writer(db_file),
            mngr_root=db_file.parent,
            call_dir=db_file.parent,
        ),
        status,
    )

    assert opened is None
    reason = status.stopped_reason()
    assert (
        reason is not None
        and reason.startswith("StoreFromNewerVersionError:")
        and "version 99" in reason
    )


def test_call_log_day_files_are_left_to_their_writer_and_a_deleted_ones_cursor_is_forgotten(
    connection: sqlite3.Connection, mngr_root: Path, call_dir: Path
) -> None:
    old_day = call_dir / "2025-06-01.jsonl"
    old_day.write_text(_call_line("c-old-77120") + "\n")
    _ingestor(connection, mngr_root, call_dir, now=1797300000.0).tick()

    kept = _ingestor(connection, mngr_root, call_dir, now=1797300000.0 + 3600).tick()
    is_kept = old_day.exists()
    old_day.unlink()
    _ingestor(connection, mngr_root, call_dir, now=1797300000.0 + 7200).tick()

    assert is_kept and kept.rows_added == 0
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM cursor WHERE path = ?", (str(old_day),)
        ).fetchone()[0]
        == 0
    )
    assert (
        connection.execute(
            "SELECT COUNT(*) FROM usage WHERE call_id = 'c-old-77120'"
        ).fetchone()[0]
        == 1
    )
