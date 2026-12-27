"""The Logs app's stand-in for the unified log store: the sample snapshot, held in memory.

Entries are kept without their ``raw`` text (the bulk of the file); one entry's raw text is read
back from the snapshot file by byte offset when someone opens it. Every query takes a list of
filters that must all match: the quick filters, each text search and each question are one
filter apiece, so the chips on screen combine exactly as shown.

Lines that look like they contain a secret are withheld whole (never rewritten): the API sends a
placeholder in their place, and never their text or raw record.
"""

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from logs.snapshot import build

# Programs spell severities their own way; for filtering only (rows always show the original),
# each spelling falls in one of these groups.
SEVERITY_GROUPS: dict[str, set[str]] = {
    "debug": {"DEBUG", "TRACE", "D", "DBG", "TRC"},
    "info": {"INFO", "SUCCESS", "I", "N", "INF"},
    "warning": {"WARN", "WARNING", "W", "WRN"},
    "error": {"ERROR", "E", "ERR"},
    "critical": {"CRITICAL", "CRIT", "FATAL", "FTL", "PNC"},
}
SEVERITY_ORDER = ["debug", "info", "warning", "error", "critical", "none"]
PROBLEM_LEVELS = SEVERITY_GROUPS["warning"] | SEVERITY_GROUPS["error"] | SEVERITY_GROUPS["critical"]


def severity_group(level: str | None) -> str:
    """Which group a severity, as written, belongs to; 'none' when the program wrote none."""
    if not level:
        return "none"
    upper = level.upper()
    return next((group for group, spellings in SEVERITY_GROUPS.items() if upper in spellings), "none")
# A web server's request line: the chat window and the desktop checking in every few seconds.
REQUEST_LINE = re.compile(r'^\S+ - - \[\d\d/\w+/\d{4} \d\d:\d\d:\d\d\] "')

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}"),
    re.compile(r"(?i)[?&](token|key|secret|password|api_key)=[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)(password|passwd|secret|api[_-]?key)\s*[=:]\s*['\"]?[^\s'\"*]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


SHOW_KINDS = ["problem", "change", "activity", "none", "info", "debug", "ping"]
DEFAULT_SHOW = ["problem", "change", "activity", "none"]


def line_kind(entry: dict[str, Any]) -> str:
    """Which kind of line this is, for the Show filter: what people and agents did first, then a
    program's own line by its status-ping shape or its severity group."""
    if entry["category"] in ("change", "activity"):
        return entry["category"]
    if entry["_ping"]:
        return "ping"
    group = entry["_sev"]
    return "problem" if group in ("warning", "error", "critical") else group


class LogFilter(FrozenModel):
    """One set of conditions. Every list is 'any of'; an empty list or null means no restriction."""

    sources: list[str] = Field(default_factory=list, description="Program names, e.g. 'chat', 'articles', 'supervisord'")
    source_kinds: list[str] = Field(default_factory=list, description="app, service, agent, routine, system or audit")
    actor_ids: list[str] = Field(default_factory=list, description="Who did it, by actor id")
    actor_kinds: list[str] = Field(default_factory=list, description="person, agent, routine or system")
    levels: list[str] = Field(default_factory=list, description="Severities as written, e.g. 'ERROR', 'WARN'; 'none' for lines with no severity")
    problems_only: bool = Field(default=False, description="Only lines whose written severity is a warning or worse")
    categories: list[str] = Field(default_factory=list, description="log, activity or change")
    event_types: list[str] = Field(default_factory=list, description="Event types as recorded, e.g. 'Edit', 'commit', 'process_shed'")
    since: str | None = Field(default=None, description="Earliest time, ISO 8601 UTC, inclusive")
    until: str | None = Field(default=None, description="Latest time, ISO 8601 UTC, exclusive")
    text: str | None = Field(default=None, description="Case-insensitive text the line's message must contain")
    show: list[str] = Field(default_factory=list, description="Kinds of line to show, any of: problem (a program's warning, error or critical line), change (a change by a person or agent), activity (anything else a person or agent did), none (a program line with no severity), info, debug, ping (a status ping); empty shows every kind")


def _norm_time(value: str | None) -> str | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def looks_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_PATTERNS)


class Store:
    """The sample timeline in memory, oldest first."""

    def __init__(self, entries: list[dict[str, Any]], offsets: list[int], path: Path, meta: dict[str, Any]) -> None:
        self.entries = entries
        self.offsets = offsets
        self.path = path
        self.meta = meta

    @staticmethod
    def matches(e: dict[str, Any], f: LogFilter, skip: str | None = None) -> bool:
        """Whether ``e`` meets ``f``; ``skip`` names one dimension to ignore (for menu counts)."""
        if f.sources and skip != "sources" and e["source"] not in f.sources:
            return False
        if f.source_kinds and e["source_kind"] not in f.source_kinds:
            return False
        actor = e["actor"]
        if f.actor_ids and skip != "actors" and (actor is None or actor["id"] not in f.actor_ids):
            return False
        if f.actor_kinds and (actor is None or actor["kind"] not in f.actor_kinds):
            return False
        if f.levels and (e["level"] or "none") not in f.levels and (e["level"] or "none").upper() not in [x.upper() for x in f.levels]:
            return False
        if f.problems_only and (e["level"] or "").upper() not in PROBLEM_LEVELS:
            return False
        if f.categories and e["category"] not in f.categories:
            return False
        if f.event_types and e["event_type"] not in f.event_types:
            return False
        since, until = _norm_time(f.since), _norm_time(f.until)
        if since and skip != "time" and e["ts"] < since:
            return False
        if until and skip != "time" and e["ts"] >= until:
            return False
        if f.show and skip != "show" and e["_kind"] not in f.show:
            return False
        if f.text and f.text.lower() not in e["_hay"]:
            return False
        return True

    def matching(self, filters: list[LogFilter], skip: str | None = None) -> list[dict[str, Any]]:
        return [e for e in self.entries if all(self.matches(e, f, skip) for f in filters)]

    def raw(self, seq: int) -> dict[str, Any]:
        with self.path.open("rb") as fh:
            fh.seek(self.offsets[seq])
            return json.loads(fh.readline())


_lock = threading.Lock()
_store: Store | None = None


def load(data_dir: Path) -> Store:
    global _store
    with _lock:
        if _store is None:
            path = data_dir / "snapshot" / "entries.jsonl"
            if not path.exists():
                # First start in this workspace: build the sample from its own records.
                build(data_dir)
            entries: list[dict[str, Any]] = []
            offsets: list[int] = []
            offset = 0
            with path.open("rb") as fh:
                for line in fh:
                    line_offset, offset = offset, offset + len(line)
                    entry = json.loads(line)
                    raw = entry.pop("raw", "") or ""
                    entry["seq"] = len(entries)
                    entry["withheld"] = looks_secret(entry["message"]) or looks_secret(raw)
                    entry["_ping"] = entry["category"] == "log" and bool(REQUEST_LINE.match(entry["message"]))
                    entry["_sev"] = severity_group(entry["level"])
                    entry["_kind"] = line_kind(entry)
                    # A withheld line never matches a text search, so its text can't be guessed by probing.
                    entry["_hay"] = "" if entry["withheld"] else entry["message"].lower()
                    entries.append(entry)
                    offsets.append(line_offset)
            meta = json.loads((data_dir / "snapshot" / "meta.json").read_text())
            _store = Store(entries=entries, offsets=offsets, path=path, meta=meta)
        return _store
