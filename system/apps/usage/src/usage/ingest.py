"""The ingest loop: every tick, read what is new in the agent histories and the call log, and sample the plan limits.

A tick costs a few ``stat`` calls per agent when nothing changed. Each file's new lines and its cursor are
written in one transaction, so a crash mid-tick re-reads at most that file's lines, which the store's
unique keys then ignore.
"""

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from loguru import logger
from pydantic import ConfigDict, Field, PrivateAttr

from usage import store
from usage.agents import (
    AgentDir,
    AgentInfo,
    StepUsage,
    find_agent_dirs,
    read_agent_info,
    step_usage,
)
from usage.calls import CALL_LOG_GLOB, call_usage
from usage.data_types import AgentKind
from usage.helpers import default_config_roots, helper_files, helper_usage
from usage.interfaces import IngestStatusInterface
from usage.limits import (
    ACCOUNT_HISTORY_PATHS,
    USAGE_STATE_PATHS,
    AccountSpan,
    account_at,
    is_same_reading,
    parse_account_history,
    read_usage_state,
)
from usage.tail import NewLines, has_news, load_cursor, read_new_lines, save_cursor

TICK_SECONDS: Final = 10.0
# After this long a stored row keeps its pointer to the source but drops its copy of the raw record.
RAW_JSON_RETENTION: Final = timedelta(days=90)
RETENTION_EVERY_SECONDS: Final = 3600.0
# A live agent's transcript and helper files are listed again this often, found or not: listing folders is most of an
# idle tick's cost, and a new file is read from its start whenever it is found. A removed agent's folder is listed
# afresh on every tick until it is finished: once mngr has written its manifest and removed the live folder, a tick
# that lists it and reads it without an error finds nothing new.
TRANSCRIPT_RELIST_SECONDS: Final = 60.0
# A finished removed agent's transcripts are looked at again this often (their sizes and mtimes), and read again if
# they changed, in case mngr preserved more of them later.
FINISHED_RECHECK_SECONDS: Final = 300.0
# What reading one source (a file, or one agent's record and folders) can fail with: it stops that source's read for
# the tick, and the rest are read as usual.
SOURCE_ERRORS: Final = (OSError, sqlite3.Error, ValueError, ArithmeticError)
# What turning one line into a row can fail with past the parsers' own checks: the line is skipped and counted.
LINE_ERRORS: Final = (ValueError, ArithmeticError)
# The longest wait between attempts while the ingest keeps failing; the wait doubles from one tick up to it.
MAX_RETRY_SECONDS: Final = 300.0


class TickStats(FrozenModel):
    """What one tick did."""

    duration_ms: float = Field(description="Wall-clock time of the tick")
    files_read: int = Field(description="Files with new lines read")
    lines_read: int = Field(description="Whole lines read from them")
    rows_added: int = Field(description="Usage rows inserted")
    lines_skipped: int = Field(description="Lines that did not parse")
    readings_added: int = Field(description="Limit readings stored")
    folder_listings: int = Field(
        description="Folders searched for an agent's transcript or helper files"
    )
    files_checked: int = Field(
        description="Source files whose size was looked at for new lines"
    )
    files_failed: int = Field(
        description="Sources whose read failed, and is tried again next tick"
    )


class _ReadCounts(FrozenModel):
    """What reading some of the sources did, summed into the tick's figures."""

    files_read: int = Field(description="Files with new lines read")
    lines_read: int = Field(description="Whole lines read from them")
    rows_added: int = Field(description="Usage rows inserted")
    lines_skipped: int = Field(description="Lines that did not parse")
    files_checked: int = Field(description="Source files whose size was looked at")
    folder_listings: int = Field(description="Folders searched for files")
    files_failed: int = Field(description="Sources whose read failed")


# A file looked at and found to hold nothing new.
_NOTHING_NEW: Final = _ReadCounts(
    files_read=0,
    lines_read=0,
    rows_added=0,
    lines_skipped=0,
    files_checked=1,
    folder_listings=0,
    files_failed=0,
)
# A source whose read failed: what it read was rolled back with its cursor, so the next tick reads it again.
_FAILED: Final = _ReadCounts(
    files_read=0,
    lines_read=0,
    rows_added=0,
    lines_skipped=0,
    files_checked=1,
    folder_listings=0,
    files_failed=1,
)


def _sum_counts(parts: list[_ReadCounts]) -> _ReadCounts:
    return _ReadCounts(
        files_read=sum(part.files_read for part in parts),
        lines_read=sum(part.lines_read for part in parts),
        rows_added=sum(part.rows_added for part in parts),
        lines_skipped=sum(part.lines_skipped for part in parts),
        files_checked=sum(part.files_checked for part in parts),
        folder_listings=sum(part.folder_listings for part in parts),
        files_failed=sum(part.files_failed for part in parts),
    )


class FileSignature(FrozenModel):
    """What a transcript looked like when its folder was finished: a change means there is more to read."""

    path: str = Field(description="The file")
    size: int = Field(description="Its size in bytes")
    mtime_ns: int = Field(description="Its modification time")


class RetentionMark(FrozenModel):
    """Where a raw-record pass stopped: every row up to ``newest_id`` older than ``cutoff`` has dropped its raw copy."""

    cutoff: str = Field(description="The pass's cutoff (UTC ISO, as rows are stamped)")
    newest_id: int = Field(description="The newest row when the pass ran")


class Ingestor(MutableModel):
    """Reads every source into the store; one instance per process is the store's only writer."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    connection: sqlite3.Connection
    mngr_root: Path
    call_dir: Path
    clock: Callable[[], float] = Field(default=time.time)
    label_mtimes: dict[str, float] = Field(default_factory=dict)
    usage_state_mtimes: dict[str, float] = Field(default_factory=dict)
    # Per agent folder: its account-move history file's mtime when last read (None: no file), and the moves it holds.
    account_histories: dict[str, tuple[float | None, tuple[AccountSpan, ...]]] = Field(
        default_factory=dict
    )
    sampler_run_id: int | None = Field(default=None)
    last_retention_at: float = Field(default=0.0)
    retention_mark: RetentionMark | None = Field(
        default=None,
        description="Where the last raw-record pass stopped; None before this process's first pass, which reads all",
    )
    transcript_lists: dict[str, tuple[float, list[Path]]] = Field(default_factory=dict)
    helper_lists: dict[str, tuple[float, list[Path]]] = Field(default_factory=dict)
    finished_removed: dict[str, tuple[FileSignature, ...]] = Field(
        default_factory=dict,
        description="The folders of removed agents whose files have all been read, with their transcripts then",
    )
    last_finished_check_at: float = Field(
        default=0.0,
        description="When the finished folders' transcripts were last looked at",
    )
    config_roots: tuple[Path, ...] = Field(default_factory=default_config_roots)
    source_errors: dict[str, str] = Field(
        default_factory=dict,
        description="Each source whose last read failed, and why; logged when it first fails or fails differently",
    )

    def tick(self) -> TickStats:
        started = time.perf_counter()
        now = self.clock()
        observed_at = datetime.fromtimestamp(now, UTC)
        agent_dirs = list(find_agent_dirs(self.mngr_root))
        live_ids = {agent.agent_id for agent in agent_dirs if agent.is_live}
        infos = self._sync_agents(agent_dirs, live_ids, now)
        self._recheck_finished(agent_dirs, now)
        parts: list[_ReadCounts] = []
        for agent in agent_dirs:
            if not agent.is_live and str(agent.path) in self.finished_removed:
                continue
            info = infos.get(agent.agent_id)
            agent_counts = self._guarded(
                str(agent.path),
                lambda agent=agent, info=info: self._read_agent(
                    agent, info, observed_at, now
                ),
            )
            if _is_finished(agent, info, agent_counts, live_ids):
                self.finished_removed[str(agent.path)] = _transcript_signature(agent)
            parts.append(agent_counts)
        for path in (
            sorted(self.call_dir.glob(CALL_LOG_GLOB)) if self.call_dir.is_dir() else []
        ):
            parts.append(
                self._guarded(
                    str(path), lambda path=path: self._read_call_log(path, observed_at)
                )
            )
        counts = _sum_counts(parts)
        readings_added = self._sample_limits(
            [a for a in agent_dirs if a.is_live], infos, now
        )
        if now - self.last_retention_at >= RETENTION_EVERY_SECONDS:
            self._apply_retention(observed_at)
            self.last_retention_at = now
        duration_ms = (time.perf_counter() - started) * 1000
        with _transaction(self.connection):
            self._mark_sampler_alive(now)
            store.set_health(self.connection, "last_tick_ms", duration_ms)
            store.set_health(self.connection, "last_tick_at", now)
            if counts.lines_skipped:
                store.add_to_health(
                    self.connection, "skipped_lines", counts.lines_skipped
                )
        return TickStats(
            duration_ms=duration_ms,
            files_read=counts.files_read,
            lines_read=counts.lines_read,
            rows_added=counts.rows_added,
            lines_skipped=counts.lines_skipped,
            readings_added=readings_added,
            folder_listings=counts.folder_listings,
            files_checked=counts.files_checked,
            files_failed=counts.files_failed,
        )

    def _recheck_finished(self, agent_dirs: list[AgentDir], now: float) -> None:
        """Every ``FINISHED_RECHECK_SECONDS``, read again each finished removed agent whose transcripts changed."""
        if now - self.last_finished_check_at < FINISHED_RECHECK_SECONDS:
            return
        self.last_finished_check_at = now
        for agent in agent_dirs:
            signature = self.finished_removed.get(str(agent.path))
            if signature is not None and _transcript_signature(agent) != signature:
                del self.finished_removed[str(agent.path)]

    def _guarded(self, source: str, read: Callable[[], _ReadCounts]) -> _ReadCounts:
        """What ``read`` of one source did; a failure is logged (once while it lasts) and stops only that source."""
        try:
            counts = read()
        except SOURCE_ERRORS as e:
            self._note_source_failure(source, e)
            return _FAILED
        self.source_errors.pop(source, None)
        return counts

    def _note_source_failure(self, source: str, error: Exception) -> None:
        """Keep why ``source`` failed, and log it when it first fails or fails in a new way."""
        reason = f"{type(error).__name__}: {error}"
        if self.source_errors.get(source) != reason:
            logger.warning("Failed to read {}, retrying each tick: {}", source, reason)
        self.source_errors[source] = reason

    def _read_agent(
        self, agent: AgentDir, info: AgentInfo | None, observed_at: datetime, now: float
    ) -> _ReadCounts:
        """Store what is new in the agent's transcripts and its helpers' session files."""
        account_id = info.account_id if info is not None else None
        spans = self._account_history_of(agent)
        transcripts, is_transcripts_listed = self._listed(
            self.transcript_lists, agent, now, agent.transcripts
        )
        helpers, is_helpers_listed = self._listed(
            self.helper_lists,
            agent,
            now,
            lambda: helper_files(agent, self.config_roots),
        )
        parts = [
            *(
                self._guarded(
                    str(path),
                    lambda path=path: self._read_transcript(
                        agent, path, account_id, observed_at, step_usage, spans
                    ),
                )
                for path in transcripts
            ),
            *(
                self._guarded(
                    str(path),
                    lambda path=path: self._read_transcript(
                        agent, path, account_id, observed_at, helper_usage, spans
                    ),
                )
                for path in helpers
            ),
        ]
        listings = _ReadCounts(
            files_read=0,
            lines_read=0,
            rows_added=0,
            lines_skipped=0,
            files_checked=0,
            folder_listings=int(is_transcripts_listed) + int(is_helpers_listed),
            files_failed=0,
        )
        return _sum_counts([*parts, listings])

    def _listed(
        self,
        cache: dict[str, tuple[float, list[Path]]],
        agent: AgentDir,
        now: float,
        list_files: Callable[[], list[Path]],
    ) -> tuple[list[Path], bool]:
        """The agent's files from ``cache``, listed again once ``TRANSCRIPT_RELIST_SECONDS`` passed; and whether they were."""
        cached = cache.get(str(agent.path))
        # A removed agent is listed afresh until it is finished, so a listing made while mngr was still copying it
        # cannot finish it.
        if (
            agent.is_live
            and cached is not None
            and now - cached[0] < TRANSCRIPT_RELIST_SECONDS
        ):
            return cached[1], False
        paths = list_files()
        cache[str(agent.path)] = (now, paths)
        return paths, True

    def _account_history_of(self, agent: AgentDir) -> tuple[AccountSpan, ...]:
        """The agent's account moves, read again when its history file changes; its stored replies are then refiled."""
        found = _first_file(agent, ACCOUNT_HISTORY_PATHS)
        mtime = found[1] if found is not None else None
        cached = self.account_histories.get(str(agent.path))
        if cached is not None and cached[0] == mtime:
            return cached[1]
        spans: tuple[AccountSpan, ...] = ()
        if found is not None:
            try:
                spans = parse_account_history(found[0].read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                spans = ()
        if spans:
            self._refile_replies(agent.agent_id, spans)
        self.account_histories[str(agent.path)] = (mtime, spans)
        return spans

    def _refile_replies(self, agent_id: str, spans: tuple[AccountSpan, ...]) -> None:
        """File each stored reply of the agent under the account it was on when the reply was sent."""
        rows = self.connection.execute(
            "SELECT id, ts, account_id FROM usage WHERE source = 'agent' AND agent_id = ?",
            (agent_id,),
        ).fetchall()
        moved = [
            (account, row["id"])
            for row in rows
            if (account := account_at(spans, row["ts"], row["account_id"]))
            != row["account_id"]
        ]
        if moved:
            with _transaction(self.connection):
                self.connection.executemany(
                    "UPDATE usage SET account_id = ? WHERE id = ?", moved
                )

    def _sync_agents(
        self, agent_dirs: list[AgentDir], live_ids: set[str], now: float
    ) -> dict[str, AgentInfo]:
        """Upsert an agent's row when its record changed; return what is known of every agent seen."""
        if not self.label_mtimes:
            for row in self.connection.execute(
                "SELECT source_path, labels_mtime FROM agents"
            ):
                if row["source_path"] and row["labels_mtime"] is not None:
                    self.label_mtimes[row["source_path"]] = row["labels_mtime"]
        known = {
            row["agent_id"]: row
            for row in self.connection.execute(
                "SELECT agent_id, account_id, source_path, removed_at FROM agents"
            )
        }
        infos: dict[str, AgentInfo] = {}
        changed: list[tuple[AgentInfo, float]] = []
        for agent in agent_dirs:
            if not agent.is_live and agent.agent_id in live_ids:
                continue
            try:
                mtime = agent.record_path.stat().st_mtime
            except OSError:
                continue
            row = known.get(agent.agent_id)
            is_moved = row is not None and row["source_path"] != str(agent.path)
            if (
                self.label_mtimes.get(str(agent.path)) == mtime
                and row is not None
                and not is_moved
            ):
                infos[agent.agent_id] = _info_from_row(row)
                continue
            try:
                info = read_agent_info(agent)
            except SOURCE_ERRORS as e:
                self._note_source_failure(str(agent.record_path), e)
                continue
            if info is None:
                continue
            infos[agent.agent_id] = info
            changed.append((info, mtime))
        gone = [
            agent_id
            for agent_id, row in known.items()
            if agent_id not in infos
            and row["removed_at"] is None
            and not Path(row["source_path"] or "/").exists()
        ]
        if changed or gone:
            with _transaction(self.connection):
                for info, mtime in changed:
                    _upsert_agent(self.connection, info, mtime)
                    self.label_mtimes[info.source_path] = mtime
                for agent_id in gone:
                    self.connection.execute(
                        "UPDATE agents SET removed_at = ? WHERE agent_id = ?",
                        (datetime.fromtimestamp(now, UTC).isoformat(), agent_id),
                    )
        return infos

    def _read_transcript(
        self,
        agent: AgentDir,
        path: Path,
        account_id: str | None,
        observed_at: datetime,
        parse: Callable[[dict[str, Any], str, Path, datetime], StepUsage | None],
        spans: tuple[AccountSpan, ...],
    ) -> _ReadCounts:
        """Store the file's new replies, each filed under the account the agent was on when it was sent.

        A reply written over several lines (one per content block, all with its response id) is one row, and a later
        line replaces what an earlier one said, as the chat's tally counts it.
        """
        new = self._new_lines(path)
        if new is None:
            return _NOTHING_NEW
        added, skipped = 0, new.skipped_long_lines
        with _transaction(self.connection):
            for line in new.lines:
                try:
                    event = json.loads(line)
                except ValueError:
                    skipped += 1
                    continue
                if not isinstance(event, dict):
                    skipped += 1
                    continue
                try:
                    reply = parse(event, agent.agent_id, path, observed_at)
                except LINE_ERRORS:
                    skipped += 1
                    continue
                if reply is None:
                    continue
                added += _store_reply(
                    self.connection,
                    agent.agent_id,
                    reply,
                    account_at(spans, reply.ts, account_id),
                )
            save_cursor(self.connection, path, new.cursor)
        return _ReadCounts(
            files_read=1,
            lines_read=len(new.lines),
            rows_added=added,
            lines_skipped=skipped,
            files_checked=1,
            folder_listings=0,
            files_failed=0,
        )

    def _read_call_log(self, path: Path, observed_at: datetime) -> _ReadCounts:
        new = self._new_lines(path)
        if new is None:
            return _NOTHING_NEW
        added, skipped = 0, new.skipped_long_lines
        with _transaction(self.connection):
            for line in new.lines:
                try:
                    record = json.loads(line)
                except ValueError:
                    skipped += 1
                    continue
                try:
                    call = (
                        call_usage(record, path, observed_at)
                        if isinstance(record, dict)
                        else None
                    )
                except LINE_ERRORS:
                    call = None
                if call is None:
                    skipped += 1
                    continue
                cursor = self.connection.execute(
                    "INSERT OR IGNORE INTO usage (source, source_key, call_id, caller, account_id, billing, model, ts, "
                    "ts_estimated, outcome, input_uncached, cache_read, cache_write, output, cost_usd, raw_ref, raw_json) "
                    "VALUES ('call', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        call.call_id,
                        call.call_id,
                        call.caller,
                        call.account_id,
                        call.billing,
                        call.model,
                        call.ts,
                        int(call.ts_estimated),
                        call.outcome,
                        call.input_uncached,
                        call.cache_read,
                        call.cache_write,
                        call.output,
                        _stored_usd(call.cost_usd),
                        call.raw_ref,
                        call.raw_json,
                    ),
                )
                added += cursor.rowcount
            save_cursor(self.connection, path, new.cursor)
        return _ReadCounts(
            files_read=1,
            lines_read=len(new.lines),
            rows_added=added,
            lines_skipped=skipped,
            files_checked=1,
            folder_listings=0,
            files_failed=0,
        )

    def _new_lines(self, path: Path) -> NewLines | None:
        """The file's lines past its cursor; None when it has none. A file that cannot be read raises OSError."""
        stat = path.stat()
        cursor = load_cursor(self.connection, path)
        if not has_news(stat, cursor):
            return None
        return read_new_lines(path, stat, cursor)

    def _sample_limits(
        self, live: list[AgentDir], infos: dict[str, AgentInfo], now: float
    ) -> int:
        """Store each limit an agent's usage file reports when it differs from the account's last stored reading.

        A reading is dated by the file's own ``observed_at`` when it has one, else by when the file was written. One
        agent's file that fails to be stored is tried again next tick and does not stop the others.
        """
        added = 0
        for agent in live:
            found = _usage_state_file(agent)
            if found is None:
                continue
            path, mtime = found
            if self.usage_state_mtimes.get(str(path)) == mtime:
                continue
            try:
                added += self._store_limits(path, mtime, infos.get(agent.agent_id))
            except SOURCE_ERRORS as e:
                self._note_source_failure(str(path), e)
                continue
            self.source_errors.pop(str(path), None)
            self.usage_state_mtimes[str(path)] = mtime
        return added

    def _store_limits(self, path: Path, mtime: float, info: AgentInfo | None) -> int:
        """Store the limits of one agent's usage file that changed since the account's last reading; how many."""
        if info is None or not info.account_id:
            return 0
        state = read_usage_state(path)
        if not state.limits:
            return 0
        observed = state.observed_at if state.observed_at is not None else mtime
        added = 0
        with _transaction(self.connection):
            for limit in state.limits:
                last = self.connection.execute(
                    "SELECT used_pct, resets_at, observed_at FROM limit_reading WHERE account_id = ? AND key = ? "
                    "ORDER BY observed_at DESC LIMIT 1",
                    (info.account_id, limit.key),
                ).fetchone()
                if last is not None and (
                    observed <= last["observed_at"]
                    or is_same_reading(
                        limit.used_pct,
                        limit.resets_at,
                        last["used_pct"],
                        last["resets_at"],
                    )
                ):
                    continue
                cursor = self.connection.execute(
                    "INSERT OR IGNORE INTO limit_reading (account_id, key, used_pct, resets_at, observed_at, agent_id) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        info.account_id,
                        limit.key,
                        limit.used_pct,
                        limit.resets_at,
                        observed,
                        info.agent_id,
                    ),
                )
                added += cursor.rowcount
        return added

    def _mark_sampler_alive(self, now: float) -> None:
        if self.sampler_run_id is None:
            cursor = self.connection.execute(
                "INSERT INTO sampler_run (started_at, last_seen_at) VALUES (?, ?)",
                (now, now),
            )
            self.sampler_run_id = cursor.lastrowid
        else:
            self.connection.execute(
                "UPDATE sampler_run SET last_seen_at = ? WHERE id = ?",
                (now, self.sampler_run_id),
            )

    def _apply_retention(self, observed_at: datetime) -> None:
        """Drop old rows' raw copies, and the cursors of call-log day files that are gone.

        The call log's writer (ai_integration's ``call_log``) deletes its own old day files; this only forgets them.
        """
        raw_cutoff = _utc_iso(observed_at - RAW_JSON_RETENTION)
        newest_id = self.connection.execute(
            "SELECT COALESCE(MAX(id), 0) FROM usage"
        ).fetchone()[0]
        mark = self.retention_mark
        # Past the first pass, only rows the last pass did not see are read: those whose time has since passed its
        # cutoff, and those added after it (a late read can add a row older than the cutoff).
        with _transaction(self.connection):
            if mark is None:
                self.connection.execute(
                    "UPDATE usage SET raw_json = NULL WHERE ts < ? AND raw_json IS NOT NULL",
                    (raw_cutoff,),
                )
            else:
                self.connection.execute(
                    "UPDATE usage SET raw_json = NULL WHERE raw_json IS NOT NULL AND ts < ? "
                    "AND (ts >= ? OR id > ?)",
                    (raw_cutoff, mark.cutoff, mark.newest_id),
                )
        self.retention_mark = RetentionMark(cutoff=raw_cutoff, newest_id=newest_id)
        call_dir_prefix = f"{self.call_dir}{os.sep}"
        gone = [
            row["path"]
            for row in self.connection.execute("SELECT path FROM cursor")
            if row["path"].startswith(call_dir_prefix)
            and not Path(row["path"]).exists()
        ]
        if gone:
            with _transaction(self.connection):
                self.connection.executemany(
                    "DELETE FROM cursor WHERE path = ?", [(path,) for path in gone]
                )


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Generator[sqlite3.Connection]:
    """One write transaction on ``connection``: committed when the block ends, rolled back when it raises."""
    connection.execute("BEGIN IMMEDIATE")
    is_committed = False
    try:
        yield connection
        connection.execute("COMMIT")
        is_committed = True
    finally:
        if not is_committed:
            connection.execute("ROLLBACK")


def _utc_iso(moment: datetime) -> str:
    """A time as usage rows are stamped: UTC ISO to the millisecond, with a Z."""
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _stored_usd(usd: Decimal | None) -> float | None:
    # The store keeps money as SQLite REAL, which has no decimal type; readers turn it back into a Decimal.
    return None if usd is None else float(usd)


def _store_reply(
    connection: sqlite3.Connection,
    agent_id: str,
    reply: StepUsage,
    account_id: str | None,
) -> int:
    """Insert the reply, or update its row from this later line of it; 1 when a row was added, else 0.

    A later line keeps what an earlier one reported that it leaves out: its tokens when it reports none, its cost when
    it reports none, its model when it names none.
    """
    existing = connection.execute(
        "SELECT id FROM usage WHERE source = 'agent' AND source_key = ?",
        (reply.source_key,),
    ).fetchone()
    is_reported = reply.input_uncached is not None or reply.output is not None
    if existing is not None:
        connection.execute(
            "UPDATE usage SET model = COALESCE(?, model), "
            "input_uncached = CASE WHEN ? THEN ? ELSE input_uncached END, "
            "cache_read = CASE WHEN ? THEN ? ELSE cache_read END, "
            "cache_write = CASE WHEN ? THEN ? ELSE cache_write END, "
            "output = CASE WHEN ? THEN ? ELSE output END, "
            "cost_usd = COALESCE(?, cost_usd), raw_ref = ?, raw_json = ? WHERE id = ?",
            (
                reply.model,
                is_reported,
                reply.input_uncached,
                is_reported,
                reply.cache_read,
                is_reported,
                reply.cache_write,
                is_reported,
                reply.output,
                _stored_usd(reply.cost_usd),
                reply.raw_ref,
                reply.raw_json,
                existing["id"],
            ),
        )
        return 0
    connection.execute(
        "INSERT INTO usage (source, source_key, agent_id, account_id, model, ts, ts_estimated, sidechain, "
        "input_uncached, cache_read, cache_write, output, cost_usd, raw_ref, raw_json) "
        "VALUES ('agent', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            reply.source_key,
            agent_id,
            account_id,
            reply.model,
            reply.ts,
            int(reply.ts_estimated),
            int(reply.sidechain),
            reply.input_uncached,
            reply.cache_read,
            reply.cache_write,
            reply.output,
            _stored_usd(reply.cost_usd),
            reply.raw_ref,
            reply.raw_json,
        ),
    )
    return 1


def _upsert_agent(
    connection: sqlite3.Connection, info: AgentInfo, mtime: float
) -> None:
    connection.execute(
        "INSERT INTO agents (agent_id, name, display_name, kind, chat_id, routine, lead_agent, account_id, harness, "
        "created_at, removed_at, source_path, labels_json, labels_mtime) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (agent_id) DO UPDATE SET name = excluded.name, display_name = excluded.display_name, "
        "kind = excluded.kind, chat_id = excluded.chat_id, routine = excluded.routine, lead_agent = excluded.lead_agent, "
        "account_id = excluded.account_id, harness = excluded.harness, "
        "created_at = COALESCE(excluded.created_at, agents.created_at), removed_at = excluded.removed_at, "
        "source_path = excluded.source_path, labels_json = excluded.labels_json, labels_mtime = excluded.labels_mtime",
        (
            info.agent_id,
            info.name,
            info.display_name,
            info.kind,
            info.chat_id,
            info.routine,
            info.lead_agent,
            info.account_id,
            info.harness,
            info.created_at,
            info.removed_at,
            info.source_path,
            json.dumps(info.labels, sort_keys=True),
            mtime,
        ),
    )


def _transcript_signature(agent: AgentDir) -> tuple[FileSignature, ...]:
    """The size and mtime of each of the agent's transcripts; a file gone between listing and stat is left out."""
    signatures: list[FileSignature] = []
    for path in agent.transcripts():
        try:
            stat = path.stat()
        except OSError:
            continue
        signatures.append(
            FileSignature(path=str(path), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        )
    return tuple(signatures)


def _is_finished(
    agent: AgentDir, info: AgentInfo | None, counts: _ReadCounts, live_ids: set[str]
) -> bool:
    """Whether a removed agent's folder has been read to its end, so later ticks can leave it alone.

    Only once mngr is done with it (its manifest is written and the live folder is gone) and only after a tick that
    listed it afresh, read every file without an error, and found nothing new.
    """
    return (
        not agent.is_live
        and info is not None
        and agent.agent_id not in live_ids
        and agent.record_path.is_file()
        and counts.files_failed == 0
        and counts.files_read == 0
    )


def _usage_state_file(agent: AgentDir) -> tuple[Path, float] | None:
    """The agent's usage file and its mtime: the first of ``USAGE_STATE_PATHS`` that exists; None when none does."""
    return _first_file(agent, USAGE_STATE_PATHS)


def _first_file(
    agent: AgentDir, candidates: tuple[Path, ...]
) -> tuple[Path, float] | None:
    """The first of ``candidates`` (relative to the agent's folder) that exists, with its mtime."""
    for relative in candidates:
        path = agent.path / relative
        try:
            return path, path.stat().st_mtime
        except OSError:
            continue
    return None


def _info_from_row(row: sqlite3.Row) -> AgentInfo:
    return AgentInfo(
        agent_id=row["agent_id"],
        name=None,
        display_name=None,
        kind=AgentKind.OTHER,
        chat_id=None,
        routine=None,
        lead_agent=None,
        account_id=row["account_id"],
        harness=None,
        created_at=None,
        removed_at=row["removed_at"],
        source_path=row["source_path"] or "",
        labels={},
    )


class IngestStatus(IngestStatusInterface):
    """The ingest's state in this process: written by the ingest thread, read by page requests."""

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _reason: str | None = PrivateAttr(default=None)

    def record_failure(self, reason: str) -> None:
        with self._lock:
            self._reason = reason

    def record_success(self) -> None:
        with self._lock:
            self._reason = None

    def stopped_reason(self) -> str | None:
        with self._lock:
            return self._reason


def retry_delay(failures: int, interval: float, max_delay: float) -> float:
    """How long to wait after ``failures`` attempts in a row failed: ``interval`` doubled for each, up to ``max_delay``."""
    return min(max_delay, interval * 2 ** max(0, failures - 1))


def _attempt[T](call: Callable[[], T], status: IngestStatusInterface) -> T | None:
    """What ``call`` returns; None when it raised, which is logged with its traceback and kept as the ingest's state.

    Any exception is caught here: the ingest thread is the app's only writer, so it must outlive a deterministic
    failure (a bug, a store from a newer version) and keep the page served with the reason, rather than end.
    """
    return logger.catch(
        message="Usage's ingest failed; retrying after a wait",
        onerror=lambda error: status.record_failure(f"{type(error).__name__}: {error}"),
        default=None,
    )(call)()


def open_ingestor_or_record_failure(
    open_ingestor: Callable[[], Ingestor], status: IngestStatusInterface
) -> Ingestor | None:
    """The ingest over the store ``open_ingestor`` opens (creating or migrating it); None when it failed to open."""
    return _attempt(open_ingestor, status)


def run_ingest_thread(
    ingestor: Ingestor | None,
    open_ingestor: Callable[[], Ingestor],
    stop: threading.Event,
    interval: float,
    max_delay: float,
    status: IngestStatusInterface,
) -> None:
    """The ingest thread's body: tick now and then every ``interval`` seconds until ``stop`` is set.

    ``ingestor`` is the ingest opened at start-up, or None when that failed, in which case the store is opened again
    first. An attempt that fails, however it fails, is logged, shown as the reason the ingest stopped, and tried again
    after ``retry_delay``; the next one that succeeds clears the reason.
    """
    current = ingestor
    failures = 0
    while not stop.is_set():
        if current is None:
            current = open_ingestor_or_record_failure(open_ingestor, status)
        stats = _attempt(current.tick, status) if current is not None else None
        if stats is None:
            failures += 1
            if stop.wait(retry_delay(failures, interval, max_delay)):
                return
            continue
        failures = 0
        status.record_success()
        if stats.rows_added or stats.lines_skipped or stats.readings_added:
            logger.info(
                "Usage ingest: {} rows, {} readings, {} skipped lines from {} files in {:.1f} ms",
                stats.rows_added,
                stats.readings_added,
                stats.lines_skipped,
                stats.files_read,
                stats.duration_ms,
            )
        if stop.wait(interval):
            return
