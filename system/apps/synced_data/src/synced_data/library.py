"""What the Synced data page shows, read from the store the datalib skill keeps.

Everything here reads the store, except ``start_sync``, which asks the running datalib server to sync (the server
does the work and writes the store; this app never writes it). The store is datalib's: its ``config.toml`` names the sources (a ``[[groups]]`` entry with
a ``type``) and the steps that sync them, each source's downloaded and derived data sit in one folder named for the
source, and ``system/supervisor.sqlite`` is the sync loop's own record of the syncs asked for (``requests``) and what
each step is doing (``steps``). Datalib's agent guide documents all three as readable by anyone, and reading the
SQLite file read-only takes no lock the loop needs.
"""

import json
import os
import sqlite3
import threading
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

# The library the workspace's datalib app serves (the datalib skill's data root). Overridable so a throwaway instance
# can read a copy of the store.
LIBRARY_ROOT: Final[Path] = Path(
    os.environ.get("SYNCED_DATA_LIBRARY_ROOT", "data/.mirrored-data")
)

# The shared search index every source feeds: shown as one line under the sources, not as a source.
SEARCH_INDEX_GROUP_ID: Final[str] = "unified_grid_and_search_index"

# What the search index is called when the config gives it no name (datalib's own default for the group).
DEFAULT_SEARCH_INDEX_NAME: Final[str] = "Document Index"

# What a search index left on disk with no step updating it is called.
OLD_SEARCH_INDEX_NAME: Final[str] = "Old search index (no longer updated)"

# Walking a big store takes most of a second, so sizes are measured at most this often.
SIZE_CACHE_SECONDS: Final[float] = 60.0

# How deep under the library root to look for the folder holding the sources' data, when it is not the root itself
# (a store whose config once named its own data folder relative to somewhere else writes it nested under ``data/``).
_DATA_FOLDER_SEARCH_DEPTH: Final[int] = 5


class StepRecord(FrozenModel):
    """One sync step of a source, as the sync loop records it."""

    step: str = Field(description="The step's id, '<source>/<function>'")
    state: str | None = Field(
        description="What the step is doing: running, waiting, off, blocked, failed, idle, stale or fresh"
    )
    state_detail: str | None = Field(description="What a waiting step waits on")
    turned_off_by: str | None = Field(
        description="Who turned the step off, when it is off"
    )
    last_success_at: str | None = Field(
        description="When the step last finished successfully (ISO 8601, UTC)"
    )
    last_error: str | None = Field(
        description="The error of the step's last run, when it failed"
    )


class SyncRecord(FrozenModel):
    """One sync someone asked for, as the sync loop records it."""

    request_id: str = Field(description="The sync request's id")
    roots: list[str] = Field(
        description="The steps the sync was asked to bring up to date"
    )
    opened_by: str = Field(description="Who asked for the sync")
    opened_at: str = Field(description="When it was asked for (ISO 8601, UTC)")
    closed_at: str | None = Field(description="When it ended, or null while it runs")
    outcome: str | None = Field(
        description="How it ended: done, failed or stopped; null while it runs"
    )
    failed_step: str | None = Field(description="The step it failed at, when it failed")


class SyncProgress(FrozenModel):
    """How far the running sync of a source has got, as the sync engine's run log records it."""

    stages_done: int = Field(
        description="How many of the source's stages this sync has finished"
    )
    stages_total: int = Field(
        description="How many stages of the source this sync runs"
    )
    stage: str | None = Field(
        description="What the stage running now does, in the person's terms"
    )
    activity: str | None = Field(
        description="What that stage says it is working on now, as it reports it"
    )
    items_downloaded: int = Field(
        description="How many records this sync has downloaded or updated so far"
    )


class SourceSummary(FrozenModel):
    """One source of synced data: what it is, how much space it takes, and its sync state."""

    source_id: str = Field(description="The source's id in the store")
    name: str = Field(description="The source's name as the person gave it")
    kind: str = Field(
        description="What service the source copies (slack, email, github, ...)"
    )
    bytes_on_disk: int | None = Field(
        description="Space the source's copy takes, or null when nothing is downloaded yet"
    )
    is_syncing: bool = Field(description="Whether a sync of this source is running now")
    sync_started_at: str | None = Field(
        description="When the running sync started (ISO 8601, UTC)"
    )
    is_paused: bool = Field(
        description="Whether the source's download step is turned off"
    )
    last_synced_at: str | None = Field(
        description="When a sync of this source last finished successfully"
    )
    last_sync_outcome: str | None = Field(
        description="How the most recent finished sync ended: done, failed or stopped"
    )
    last_sync_ended_at: str | None = Field(
        description="When the most recent finished sync ended"
    )
    config_entry: dict[str, Any] = Field(
        description="The source's entry in the store's config, as written"
    )
    steps: list[StepRecord] = Field(
        description="The source's sync steps as the sync loop records them"
    )
    recent_syncs: list[SyncRecord] = Field(
        description="The source's most recent syncs, newest first"
    )
    progress: SyncProgress | None = Field(
        default=None, description="How far the running sync has got, while one runs"
    )


class LibraryResponse(FrozenModel):
    """Everything the page shows."""

    is_set_up: bool = Field(
        description="Whether any synced data has been set up in this workspace"
    )
    sources: list[SourceSummary] = Field(
        description="Each source, in the order the config lists them"
    )
    search_index_name: str = Field(
        description="The shared search index's name, as the store's config gives it"
    )
    search_index_bytes: int | None = Field(
        description="Space the search index across every source takes"
    )
    total_bytes: int | None = Field(
        description="Space all synced data takes, search index included"
    )
    is_any_syncing: bool = Field(description="Whether any sync is running now")
    sizes_measured_at: float | None = Field(
        description="When the sizes were measured (Unix seconds)"
    )
    search_index: SourceSummary | None = Field(
        default=None,
        description="The shared search index every source feeds, with its size and sync state; it has no syncs of its own",
    )
    library_folder: str = Field(
        description="The folder all synced data sits in (absolute path)"
    )


def _folder_bytes(folder: Path) -> int:
    """Bytes in the files under ``folder``, not following links."""
    total = 0
    pending = [folder]
    while pending:
        current = pending.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def find_data_folder(root: Path, group_ids: list[str]) -> Path | None:
    """The folder holding one subfolder per source: the library root itself, or one nested under its ``data/``."""
    if any((root / group_id).is_dir() for group_id in group_ids):
        return root
    frontier = [root / "data"]
    for _ in range(_DATA_FOLDER_SEARCH_DEPTH):
        next_frontier: list[Path] = []
        for folder in frontier:
            if any((folder / group_id).is_dir() for group_id in group_ids):
                return folder
            try:
                next_frontier.extend(
                    sorted(child for child in folder.iterdir() if child.is_dir())
                )
            except OSError:
                continue
        frontier = next_frontier
    return None


class _SizeCache:
    """Folder sizes measured at most once per ``SIZE_CACHE_SECONDS``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._measured: dict[Path, tuple[float, int]] = {}

    def bytes_of(self, folder: Path) -> tuple[int, float]:
        now = time.time()
        with self._lock:
            cached = self._measured.get(folder)
            if cached is not None and now - cached[0] < SIZE_CACHE_SECONDS:
                return cached[1], cached[0]
        size = _folder_bytes(folder)
        with self._lock:
            self._measured[folder] = (now, size)
        return size, now


_SIZE_CACHE: Final[_SizeCache] = _SizeCache()


def _read_loop_record(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The sync loop's ``steps`` and ``requests`` rows, or nothing when the record is missing or unreadable."""
    database = root / "system" / "supervisor.sqlite"
    if not database.is_file():
        return [], []
    try:
        connection = sqlite3.connect(
            f"file:{database.absolute()}?mode=ro", uri=True, timeout=2.0
        )
    except sqlite3.Error:
        return [], []
    try:
        connection.row_factory = sqlite3.Row
        steps: list[dict[str, Any]] = [
            dict(row) for row in connection.execute("SELECT * FROM steps")
        ]
        requests: list[dict[str, Any]] = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM requests ORDER BY opened_at_utc DESC"
            )
        ]
    except sqlite3.Error:
        return [], []
    finally:
        connection.close()
    return steps, requests


# What each kind of stage does, in the person's terms, by the function name the config gives it.
_STAGE_LABELS: Final[dict[str, str]] = {
    "ingest": "Downloading",
    "render_markdown": "Preparing documents",
    "keyword_index": "Indexing for search",
    "embed": "Indexing for search",
    "grid_index": "Updating the index",
    "qmd_aggregator": "Updating the index",
    "unified_grid_and_search_index": "Updating the index",
}
_FINISHED_STAGE_STATES: Final[frozenset[str]] = frozenset(
    {"succeeded", "failed", "skipped", "done"}
)


def _read_running_run(
    root: Path, open_request_ids: list[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The stages and counters of the sync running now, from the run log; nothing when no sync runs. Since datalib
    0.61 that is the work recorded against the open sync requests; before it, the latest unfinished sync run."""
    database = root / "system" / "runs" / "runs.sqlite"
    if not database.is_file():
        return [], []
    try:
        connection = sqlite3.connect(
            f"file:{database.absolute()}?mode=ro", uri=True, timeout=2.0
        )
    except sqlite3.Error:
        return [], []
    try:
        connection.row_factory = sqlite3.Row
        if open_request_ids and _has_table(connection, "invocation_requests"):
            marks = ",".join("?" * len(open_request_ids))
            serving = (
                f"SELECT invocation_id FROM invocation_requests WHERE request_id IN ({marks})"
            )
            invocations = [
                dict(row)
                for row in connection.execute(
                    f"SELECT invocation_id, step, state, started_at_utc, msg FROM invocations "
                    f"WHERE verb IS NULL AND invocation_id IN ({serving}) ORDER BY started_at_utc",
                    tuple(open_request_ids),
                )
            ]
            if invocations:
                # A stage retried within the sync counts once, as its newest attempt.
                stages = list({str(row["step"]): row for row in invocations}.values())
                newest = {str(row["invocation_id"]) for row in stages}
                counters = [
                    dict(row)
                    for row in connection.execute(
                        f"SELECT invocation_id, step, name, labels, value FROM invocation_metrics "
                        f"WHERE invocation_id IN ({serving})",
                        tuple(open_request_ids),
                    )
                    if str(row["invocation_id"]) in newest
                ]
                return stages, counters
        run = connection.execute(
            "SELECT run_id FROM runs WHERE finished_at_utc IS NULL AND kind = 'sync' "
            "ORDER BY started_at_utc DESC LIMIT 1"
        ).fetchone()
        if run is None:
            return [], []
        stages = [
            dict(row)
            for row in connection.execute(
                "SELECT step, state, started_at_utc, msg FROM step_runs WHERE run_id = ?",
                (run["run_id"],),
            )
        ]
        counters = [
            dict(row)
            for row in connection.execute(
                "SELECT step, name, labels, value FROM metrics WHERE run_id = ?",
                (run["run_id"],),
            )
        ]
    except sqlite3.Error:
        return [], []
    finally:
        connection.close()
    return stages, counters


def _progress_of(
    group_id: str, stages: list[dict[str, Any]], counters: list[dict[str, Any]]
) -> SyncProgress | None:
    """How far the running sync of one source has got, or None when it runs none of the source's stages."""
    own = [stage for stage in stages if _belongs_to(str(stage.get("step")), group_id)]
    if not own:
        return None
    running = sorted(
        (stage for stage in own if stage.get("state") == "running"),
        key=lambda stage: str(stage.get("started_at_utc") or ""),
    )
    if not running and all(
        stage.get("state") in _FINISHED_STAGE_STATES for stage in own
    ):
        return None
    current = running[0] if running else None
    function = str(current["step"]).split("/", 1)[1] if current else ""
    downloaded = sum(
        int(counter.get("value") or 0)
        for counter in counters
        if _belongs_to(str(counter.get("step")), group_id)
        and counter.get("name") == "rows_upserted_total"
    )
    return SyncProgress(
        stages_done=sum(
            1 for stage in own if stage.get("state") in _FINISHED_STAGE_STATES
        ),
        stages_total=len(own),
        stage=_STAGE_LABELS.get(function, "Working") if current else "Waiting to start",
        activity=(current.get("msg") or None) if current else None,
        items_downloaded=downloaded,
    )


def _roots_of(request_row: Mapping[str, Any]) -> list[str]:
    try:
        roots = json.loads(request_row.get("roots") or "[]")
    except json.JSONDecodeError:
        return []
    return [str(root) for root in roots] if isinstance(roots, list) else []


def _sync_record(request_row: Mapping[str, Any]) -> SyncRecord:
    return SyncRecord(
        request_id=str(request_row.get("id")),
        roots=_roots_of(request_row),
        opened_by=str(request_row.get("opened_by") or ""),
        opened_at=str(request_row.get("opened_at_utc") or ""),
        closed_at=request_row.get("closed_at_utc"),
        outcome=request_row.get("outcome"),
        failed_step=request_row.get("failed_step"),
    )


def _step_record(step_row: Mapping[str, Any]) -> StepRecord:
    return StepRecord(
        step=str(step_row.get("step")),
        state=step_row.get("state"),
        state_detail=step_row.get("state_detail"),
        turned_off_by=step_row.get("turned_off_by"),
        last_success_at=step_row.get("last_success_at_utc"),
        last_error=step_row.get("last_error"),
    )


def _belongs_to(step_id: str, group_id: str) -> bool:
    return step_id.startswith(group_id + "/")


def _summarize_source(
    group: Mapping[str, Any],
    data_folder: Path | None,
    step_rows: list[dict[str, Any]],
    request_rows: list[dict[str, Any]],
    run_stages: list[dict[str, Any]],
    run_counters: list[dict[str, Any]],
) -> tuple[SourceSummary, float | None]:
    group_id = str(group["id"])
    steps = [
        _step_record(row)
        for row in step_rows
        if _belongs_to(str(row.get("step")), group_id)
    ]
    syncs = [
        _sync_record(row)
        for row in request_rows
        if any(_belongs_to(root, group_id) for root in _roots_of(row))
    ]
    open_syncs = [sync for sync in syncs if sync.closed_at is None]
    finished_syncs = [sync for sync in syncs if sync.closed_at is not None]
    successful_syncs = [sync for sync in finished_syncs if sync.outcome == "done"]
    is_running = any(step.state == "running" for step in steps)
    progress = _progress_of(group_id, run_stages, run_counters)
    if not group.get("type") and steps and all(step.last_success_at for step in steps):
        # The search index has no syncs of its own: it is up to date as of its stages' last success.
        successful_at = min(str(step.last_success_at) for step in steps)
    else:
        successful_at = None
    is_paused = any(
        step.step == f"{group_id}/ingest" and step.state == "off" for step in steps
    )
    measured_at: float | None = None
    bytes_on_disk: int | None = None
    if data_folder is not None and (data_folder / group_id).is_dir():
        bytes_on_disk, measured_at = _SIZE_CACHE.bytes_of(data_folder / group_id)
    summary = SourceSummary(
        source_id=group_id,
        name=str(group.get("name") or group_id),
        kind=str(group.get("type") or "index"),
        bytes_on_disk=bytes_on_disk,
        is_syncing=bool(open_syncs) or is_running or progress is not None,
        sync_started_at=min(sync.opened_at for sync in open_syncs)
        if open_syncs
        else None,
        is_paused=is_paused,
        last_synced_at=max(str(sync.closed_at) for sync in successful_syncs)
        if successful_syncs
        else successful_at,
        last_sync_outcome=finished_syncs[0].outcome if finished_syncs else None,
        last_sync_ended_at=finished_syncs[0].closed_at if finished_syncs else None,
        config_entry=dict(group),
        steps=steps,
        recent_syncs=syncs[:10],
        progress=progress,
    )
    return summary, measured_at


def _folder_as_shown(root: Path) -> str:
    """``root`` as an absolute path under the workspace's own spelling (``~/workspace``) when it lies there, which is
    the spelling Files shows; the resolved path otherwise."""
    resolved = root.resolve()
    workspace = Path.home() / "workspace"
    try:
        return str(workspace / resolved.relative_to(workspace.resolve()))
    except ValueError:
        return str(resolved)


def read_library(root: Path = LIBRARY_ROOT) -> LibraryResponse:
    """Read the sources, their sizes and their sync state from the store at ``root``."""
    config_path = root / "config.toml"
    if not config_path.is_file():
        return LibraryResponse(
            is_set_up=False,
            sources=[],
            search_index_name=DEFAULT_SEARCH_INDEX_NAME,
            search_index_bytes=None,
            total_bytes=None,
            is_any_syncing=False,
            sizes_measured_at=None,
            library_folder=_folder_as_shown(root),
        )
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        config = {}
    groups = [
        group
        for group in config.get("groups", [])
        if isinstance(group, dict) and "id" in group
    ]
    source_groups = [group for group in groups if group.get("type")]
    data_folder = find_data_folder(root, [str(group["id"]) for group in groups])
    step_rows, request_rows = _read_loop_record(root)
    run_stages, run_counters = _read_running_run(
        root, [str(row["id"]) for row in request_rows if row.get("closed_at_utc") is None]
    )
    sources: list[SourceSummary] = []
    measured_times: list[float] = []
    for group in source_groups:
        summary, measured_at = _summarize_source(
            group, data_folder, step_rows, request_rows, run_stages, run_counters
        )
        sources.append(summary)
        if measured_at is not None:
            measured_times.append(measured_at)
    search_index_bytes: int | None = None
    if data_folder is not None and (data_folder / SEARCH_INDEX_GROUP_ID).is_dir():
        search_index_bytes, measured_at = _SIZE_CACHE.bytes_of(
            data_folder / SEARCH_INDEX_GROUP_ID
        )
        measured_times.append(measured_at)
    search_index_group = next(
        (group for group in groups if group.get("id") == SEARCH_INDEX_GROUP_ID), {}
    )
    # An index on disk that no config step updates any more (a store switched to downloads alone) is named as such.
    search_index_name = (
        str(search_index_group.get("name") or DEFAULT_SEARCH_INDEX_NAME)
        if search_index_group
        else OLD_SEARCH_INDEX_NAME
    )
    search_index: SourceSummary | None = None
    if search_index_group:
        search_index, _ = _summarize_source(
            {**search_index_group, "name": search_index_name},
            data_folder,
            step_rows,
            request_rows,
            run_stages,
            run_counters,
        )
    known_sizes = [
        source.bytes_on_disk for source in sources if source.bytes_on_disk is not None
    ]
    if search_index_bytes is not None:
        known_sizes.append(search_index_bytes)
    return LibraryResponse(
        is_set_up=True,
        sources=sources,
        search_index_name=search_index_name,
        search_index_bytes=search_index_bytes,
        total_bytes=sum(known_sizes) if known_sizes else None,
        is_any_syncing=any(source.is_syncing for source in sources),
        sizes_measured_at=min(measured_times) if measured_times else None,
        search_index=search_index,
        library_folder=_folder_as_shown(root),
    )


# The running datalib server, which runs every sync. Overridable so a throwaway instance can point at a fake one.
DATALIB_ORIGIN: Final[str] = os.environ.get(
    "SYNCED_DATA_DATALIB_ORIGIN", "http://127.0.0.1:8731"
)
# Who the sync loop records as having asked, which datalib's own screens show.
SYNC_REQUESTED_BY: Final[str] = "Synced data"
_DATALIB_TIMEOUT_SECONDS: Final[float] = 30.0


class SyncStartError(Exception):
    """A sync could not be started; the message says why, in the person's terms."""


class UnknownSourceError(SyncStartError):
    """The source asked for is not in the store's config."""


def _download_steps_of(config: Mapping[str, Any], source_id: str) -> list[str]:
    """A source's first steps: the ones that read nothing else, which a sync brings up to date (the rest follow)."""
    # A step names itself by ``id = "<source>/<function>"`` since datalib 0.61, and by ``group`` and ``function``
    # before it.
    found: list[str] = []
    for step in config.get("steps", []):
        if not isinstance(step, dict) or step.get("inputs"):
            continue
        if "id" in step:
            step_id = str(step["id"])
        elif "group" in step and "function" in step:
            step_id = f"{step['group']}/{step['function']}"
        else:
            continue
        if _belongs_to(step_id, source_id):
            found.append(step_id)
    return found


def start_sync(
    source_id: str | None, root: Path = LIBRARY_ROOT, origin: str = DATALIB_ORIGIN
) -> list[str]:
    """Ask the datalib server to sync one source (or every source, for None); return the sync request ids."""
    roots: list[str] = []
    if source_id is not None:
        try:
            config = tomllib.loads((root / "config.toml").read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise SyncStartError("The list of sources couldn't be read.") from error
        roots = _download_steps_of(config, source_id)
        if not roots:
            raise UnknownSourceError(f"There's no source called {source_id!r}.")
    try:
        token = (root / "system" / "api-token").read_text(encoding="utf-8").strip()
    except OSError as error:
        raise SyncStartError(
            "Syncing isn't running in this workspace right now."
        ) from error
    request = urllib.request.Request(
        f"{origin}/api/requests",
        data=json.dumps({"roots": roots, "by": SYNC_REQUESTED_BY}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=_DATALIB_TIMEOUT_SECONDS) as response:
            opened = json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace").strip()[:300]
        raise SyncStartError(f"The sync was refused: {detail or error.code}") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise SyncStartError(
            "Syncing isn't responding right now. Try again in a minute."
        ) from error
    return [str(item.get("id")) for item in opened if isinstance(item, dict)]


# The levels a log line can have, most serious first.
LOG_LEVELS: Final[tuple[str, ...]] = ("error", "warn", "info", "debug", "trace")

# How many lines of one sync's log the page is sent at most: the last ones, where a failure is.
SYNC_LOG_LINE_LIMIT: Final[int] = 2000


class UnknownSyncError(Exception):
    """No sync with the asked-for id is in the sync loop's record."""


class LogLine(FrozenModel):
    """One line a sync's stages wrote to the sync engine's run log."""

    at: str = Field(description="When it was written (ISO 8601, UTC)")
    level: str = Field(description="How serious it is: debug, info, warn or error")
    step: str | None = Field(description="The step that wrote it, '<source>/<function>'")
    message: str = Field(description="The line, as written")


class StageOutcome(FrozenModel):
    """How one stage of a sync ended."""

    step: str = Field(description="The step's id, '<source>/<function>'")
    stage: str = Field(description="What the stage does, in the person's terms")
    state: str = Field(description="How it ended: succeeded, failed, skipped, or running")
    error: str | None = Field(description="Why it failed, as the engine recorded it")


class SyncLogResponse(FrozenModel):
    """What one sync did, from the sync engine's run log: each stage's outcome and the lines it wrote."""

    request_id: str = Field(description="The sync's id")
    source_id: str = Field(description="The source it synced")
    opened_at: str = Field(description="When it was asked for (ISO 8601, UTC)")
    closed_at: str | None = Field(description="When it ended, or null while it runs")
    outcome: str | None = Field(description="How it ended: done, failed or stopped; null while it runs")
    failed_step: str | None = Field(description="The step it failed at, when it failed")
    is_log_kept: bool = Field(
        description="Whether the run log still holds this sync (it starts with the engine's current build)"
    )
    stages: list[StageOutcome] = Field(description="How each of the source's stages ended in this sync")
    lines: list[LogLine] = Field(description="The log lines the sync's stages wrote, oldest first")
    lines_left_out: int = Field(description="Earlier lines at the levels shown, past the limit, not sent")
    min_level: str = Field(description="The least serious level shown: error, warn, info, debug or trace")
    level_counts: dict[str, int] = Field(description="How many lines the sync wrote at each level")
    log_file: str = Field(description="The run log file every line comes from (absolute path)")


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
        is not None
    )


def _levels_from(min_level: str) -> tuple[str, ...]:
    """The levels at ``min_level`` and above, most serious first."""
    return LOG_LEVELS[: LOG_LEVELS.index(min_level) + 1] if min_level in LOG_LEVELS else LOG_LEVELS


def read_sync_log(
    request_id: str,
    min_level: str = "error",
    root: Path = LIBRARY_ROOT,
    line_limit: int = SYNC_LOG_LINE_LIMIT,
    only_levels: tuple[str, ...] | None = None,
) -> SyncLogResponse:
    """The log of one sync, narrowed to the stages of the source it synced: since datalib 0.61 the work the engine
    recorded against this sync's request, and before it the engine runs that overlap the sync in time."""
    _, requests = _read_loop_record(root)
    request = next((row for row in requests if row.get("id") == request_id), None)
    if request is None:
        raise UnknownSyncError(f"No sync with id {request_id}")
    record = _sync_record(request)
    source_ids = sorted({root_step.split("/", 1)[0] for root_step in record.roots})
    source_id = source_ids[0] if source_ids else ""
    database = root / "system" / "runs" / "runs.sqlite"
    stages: list[StageOutcome] = []
    lines: list[LogLine] = []
    left_out = 0
    level_counts: dict[str, int] = {}
    is_kept = False
    if database.is_file():
        try:
            connection = sqlite3.connect(f"file:{database.absolute()}?mode=ro", uri=True, timeout=2.0)
        except sqlite3.Error:
            connection = None
        if connection is not None:
            try:
                connection.row_factory = sqlite3.Row
                stage_rows: list[sqlite3.Row] = []
                scope = ""
                scope_params: tuple[Any, ...] = ()
                if _has_table(connection, "invocation_requests"):
                    stage_rows = connection.execute(
                        "SELECT i.step, i.state, i.error FROM invocations i JOIN invocation_requests r "
                        "USING (invocation_id) WHERE r.request_id = ? AND i.verb IS NULL ORDER BY i.started_at_utc",
                        (request_id,),
                    ).fetchall()
                    scope = "invocation_id IN (SELECT invocation_id FROM invocation_requests WHERE request_id = ?)"
                    scope_params = (request_id,)
                if not stage_rows:
                    # Before 0.61 the run log stamps a run's start to the whole second, so a run that starts with the
                    # sync can read as starting a moment before it was asked for: overlap, not containment, ties them.
                    run_ids = [
                        row["run_id"]
                        for row in connection.execute(
                            "SELECT run_id FROM runs WHERE kind = 'sync' AND started_at_utc <= ? "
                            "AND (finished_at_utc IS NULL OR finished_at_utc >= ?) ORDER BY started_at_utc",
                            (record.closed_at or "9999", record.opened_at[:19]),
                        )
                    ]
                    marks = ",".join("?" * len(run_ids))
                    scope = f"run_id IN ({marks}) AND step LIKE ?"
                    scope_params = (*run_ids, f"{source_id}/%")
                    stage_rows = (
                        connection.execute(
                            f"SELECT step, state, error FROM step_runs WHERE {scope} ORDER BY started_at_utc",
                            scope_params,
                        ).fetchall()
                        if run_ids
                        else []
                    )
                is_kept = bool(stage_rows)
                # A stage retried within one sync shows its last attempt.
                last_of_step = {str(row["step"]): row for row in stage_rows}
                for step, row in last_of_step.items():
                    function = step.split("/", 1)[-1]
                    stages.append(
                        StageOutcome(
                            step=step,
                            stage=_STAGE_LABELS.get(function, function.replace("_", " ").capitalize()),
                            state=str(row["state"]),
                            error=row["error"],
                        )
                    )
                if is_kept:
                    level_counts = {
                        str(row["level"]): int(row["n"])
                        for row in connection.execute(
                            f"SELECT level, count(*) AS n FROM log WHERE {scope} GROUP BY level", scope_params
                        )
                    }
                    levels = (
                        tuple(level for level in only_levels if level in LOG_LEVELS)
                        if only_levels is not None
                        else _levels_from(min_level)
                    ) or _levels_from(min_level)
                    level_marks = ",".join("?" * len(levels))
                    rows = connection.execute(
                        f"SELECT ts_utc, level, step, msg FROM log WHERE {scope} AND level IN ({level_marks}) "
                        "ORDER BY seq DESC LIMIT ?",
                        (*scope_params, *levels, line_limit),
                    ).fetchall()
                    lines = [
                        LogLine(at=row["ts_utc"], level=row["level"], step=row["step"], message=row["msg"])
                        for row in reversed(rows)
                    ]
                    left_out = sum(level_counts.get(level, 0) for level in levels) - len(lines)
            except sqlite3.Error:
                pass
            finally:
                connection.close()
    return SyncLogResponse(
        request_id=record.request_id,
        source_id=source_id,
        opened_at=record.opened_at,
        closed_at=record.closed_at,
        outcome=record.outcome,
        failed_step=record.failed_step,
        is_log_kept=is_kept,
        stages=stages,
        lines=lines,
        lines_left_out=left_out,
        min_level=min_level if min_level in LOG_LEVELS else LOG_LEVELS[-1],
        level_counts=level_counts,
        log_file=str(Path(_folder_as_shown(root)) / "system" / "runs" / "runs.sqlite"),
    )


def sync_log_text(request_id: str, root: Path = LIBRARY_ROOT) -> str:
    """One sync's whole log as plain text, detailed lines included, for downloading: a header naming the sync, each
    failed stage's error, then every line oldest first."""
    log = read_sync_log(request_id, min_level="trace", root=root, line_limit=-1)
    header = [
        f"Sync {log.request_id} of {log.source_id}",
        f"Asked for: {log.opened_at}",
        f"Ended: {log.closed_at or 'still running'} ({log.outcome or 'running'})",
        f"From: {log.log_file}",
        "",
    ]
    if not log.is_log_kept:
        header.append("No log was kept for this sync.")
    for stage in log.stages:
        header.append(f"{stage.step}: {stage.state}")
        if stage.error:
            header.extend(["", stage.error, ""])
    lines = [f"{line.at} {line.level.upper():5} {line.step or '-'} {line.message}" for line in log.lines]
    return "\n".join(header + [""] + lines) + "\n"
