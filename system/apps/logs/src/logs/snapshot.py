"""Build the Logs app's sample timeline from this workspace's real records.

The viewer's real backend (a collector over every log in the workspace) does not exist yet. Until
it does, this reads the records the workspace already keeps -- every supervised program's log,
agent transcripts, the project history, window activity, routine runs, memory-guard stops,
backup events -- into ``<DATA_DIR>/snapshot/entries.jsonl``.

Ground rule: every entry carries its text and severity exactly as the program wrote them. Nothing
is reworded, no severity is invented or changed (a line with none has ``level: null``), and lines
are never merged. Each entry keeps its untouched original in ``raw`` and where it came from in
``origin``. Two things here are sample-only, standing in for the logging standard the real
system relies on: times written without a zone are placed in UTC by working out the zone each
file used, and three made-up teammates are added (``fields.synthetic``), with records in the
proposed audit-event format, to show a shared workspace.

Run: ``uv run --no-sync --project system/apps/logs python -m logs.snapshot``
"""

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from loguru import logger

def workspace_time_zone() -> ZoneInfo:
    """The time zone the workspace's programs write their zone-less times in: the user's setting, else UTC."""
    try:
        return ZoneInfo(Path("data/.state/user_timezone").read_text().strip())
    except (OSError, ValueError, KeyError):
        return ZoneInfo("UTC")


LOCAL_TZ = workspace_time_zone()
SUPERVISOR_DIR = Path("/var/log/supervisor")
MNGR_DIR = Path(os.environ.get("MNGR_HOST_DIR") or Path.home() / ".mngr")
STATE_DIR = Path("data/.state")

LOGURU = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) \| (\w+)\s*\| ([^ ]+) - (.*)$")
LOGURU_NO_TS = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL|SUCCESS|TRACE)\s+\| ([^ ]+) - (.*)$")
SUPERVISORD = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d+) (\w+) (.*)$")
ISO_Z = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z) (.*)$")
WERKZEUG = re.compile(r'^\S+ - - \[(\d\d/\w+/\d{4} \d\d:\d\d:\d\d)\] "')
ANSI = re.compile(r"\x1b\[[0-9;]*m")
# The Sharing service's tunnel: "2026-12-02 15:20:39.830 [I] [client/control.go:165] ..." (local time).
FRP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) \[([A-Z])\] (.*)$")
# The Terminal's web socket library: "[2026/11/20 01:18:23:5863] N: ..." (local time).
LWS = re.compile(r"^\[(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d):\d+\] ([A-Z]): (.*)$")
# The Screen's sound service: "W: [pulseaudio] main.c: ..." (no time).
# The Screen's stream server: "6:23PM INF preflight complete ..." (time of day only, no date).
ZEROLOG = re.compile(r"^\d{1,2}:\d\d(?:AM|PM) (TRC|DBG|INF|WRN|ERR|FTL|PNC) (.*)$")
LETTER_LEVEL = re.compile(r"^([DIWEN]): (\[.*)$")

PROGRAM_LABELS = {
    "chat": "Chat", "system_interface": "Desktop", "files": "Files", "articles": "Articles",
    "articles-lab": "Articles (preview)", "reading-lab": "Reading (preview)", "whats-changed": "What's Changed",
    "changes-preview": "Changes (preview)", "changes-sample": "Changes (sample)", "routines": "Routines",
    "terminal": "Terminal", "terminal-pty": "Terminal", "system-monitor": "System Monitor", "host-backup": "Backups",
    "earlyoom": "Memory guard", "share-gateway": "Sharing", "screen": "Screen", "screen-neko": "Screen",
    "screen-session": "Screen", "screen-xorg": "Screen", "screen-pulse": "Screen", "screen-watch": "Screen",
    "cron": "Scheduler", "agent-observer": "Agent observer", "owner-exec": "Owner commands", "env-converge": "Setup",
    "oom-tag-backstop": "Memory guard", "resource_sampler": "Resource sampler",
    "publish_cgroup_meminfo": "Resource sampler", "getting-started": "Getting Started",
    "onboarding-checklist": "Onboarding checklist", "style-guide": "Style guide", "logs": "Logs",
    "supervisord": "Program supervisor", "agent": "Agents", "mngr": "Agent manager", "history": "Project history",
    "audit": "Audit events",
}
APP_PROGRAMS = {
    "chat", "system_interface", "files", "articles", "articles-lab", "reading-lab", "whats-changed",
    "changes-preview", "changes-sample", "routines", "terminal", "system-monitor", "getting-started",
    "onboarding-checklist", "style-guide", "logs", "screen",
}
# Lines a program wrote with a severity keep it, spelled as the program spelled it.
LEVEL_WORDS = {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARN", "WARNING", "ERROR", "CRITICAL", "CRIT", "FATAL",
               "D", "I", "N", "W", "E", "TRC", "DBG", "INF", "WRN", "ERR", "FTL", "PNC"}


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    value = value.rstrip("Z")
    if "." in value:
        head, frac = value.split(".", 1)
        value = f"{head}.{frac[:6]}"
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def naive_time(text: str) -> datetime | None:
    if m := LOGURU.match(text):
        return datetime.strptime(m.group(1)[:26], "%Y-%m-%d %H:%M:%S.%f")
    if m := SUPERVISORD.match(text):
        return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    if m := WERKZEUG.match(text):
        return datetime.strptime(m.group(1), "%d/%b/%Y %H:%M:%S")
    if m := FRP.match(text):
        return datetime.strptime(m.group(1)[:26], "%Y-%m-%d %H:%M:%S.%f")
    if m := LWS.match(text):
        return datetime.strptime(m.group(1), "%Y/%m/%d %H:%M:%S")
    return None


def guess_line_zones(lines: list[str], mtime: datetime) -> dict[int, Any]:
    """Sample-only: which zone each zone-less time is in, by line number. Programs here disagree
    (some write UTC, some Pacific, none say) and one switched at a restart, so walk the file
    backwards from when it was last written, keeping the previous line's zone unless that reading
    would land after the line below it."""
    zones: dict[int, Any] = {}
    bound = mtime + timedelta(seconds=120)
    zone: Any = None
    for index in range(len(lines) - 1, -1, -1):
        naive = naive_time(ANSI.sub("", lines[index]))
        if naive is None:
            continue
        candidates = ((zone,) if zone else ()) + (LOCAL_TZ, timezone.utc)
        options = [tz for tz in candidates if naive.replace(tzinfo=tz) <= bound]
        if zone is None and options:
            options.sort(key=lambda tz: bound - naive.replace(tzinfo=tz))
        zone = options[0] if options else (zone or timezone.utc)
        zones[index + 1] = zone
        bound = naive.replace(tzinfo=zone) + timedelta(seconds=1)
    return zones


class Builder:
    """Collects entries and what is known about each agent while reading the sources."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.agent_names: dict[str, str] = {}
        self.agent_leads: dict[str, str] = {}

    def add(self, *, ts: datetime, source: str, source_kind: str, level: str | None, message: str, raw: str,
            origin: dict[str, Any], actor: dict[str, str] | None, stream: str = "event", category: str = "log",
            event_type: str | None = None, fields: dict[str, Any] | None = None, agent_id: str | None = None,
            chat_id: str | None = None) -> None:
        key = f"{origin.get('path')}:{origin.get('line', '')}:{origin.get('commit', '')}:{iso(ts)}:{message[:80]}"
        self.entries.append({
            "id": hashlib.sha1(key.encode()).hexdigest()[:16],
            "ts": iso(ts),
            "source": source,
            "source_label": PROGRAM_LABELS.get(source, source),
            "source_kind": source_kind,
            "stream": stream,
            "level": level,
            "category": category,
            "event_type": event_type,
            "actor": actor,
            "message": message,
            "fields": fields or {},
            "agent_id": agent_id,
            "chat_id": chat_id,
            "raw": raw,
            "origin": origin,
        })

    def agent_actor(self, agent_id: str) -> dict[str, str]:
        name = self.agent_names.get(agent_id, agent_id[:14])
        lead = self.agent_leads.get(agent_id)
        # Only what the agent's own record says: a background agent names the chat that launched it.
        actor = {"kind": "agent", "id": agent_id, "name": name}
        if lead:
            actor["on_behalf_of"] = f"the chat \"{self.agent_names.get(lead, lead)}\""
        return actor



def read_supervisor_logs(b: Builder) -> None:
    """One entry per line, text and severity as written."""
    for path in sorted(SUPERVISOR_DIR.glob("*.log")):
        name = path.name
        if name.startswith("screen-xorg.Xorg") or name == "routines-tick.log":
            continue
        if name == "supervisord.log":
            program, stream = "supervisord", "stdout"
        else:
            match = re.match(r"^(.*?)-(stdout|stderr)", name)
            if not match:
                continue
            program, stream = match.group(1), match.group(2)
        kind = "app" if program in APP_PROGRAMS else "service"
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        zones = guess_line_zones(lines, mtime)
        parsed: list[tuple[int, str, datetime | None, str | None, str, dict[str, Any]]] = []
        for line_no, raw_line in enumerate(lines, start=1):
            text = ANSI.sub("", raw_line).rstrip()
            if not text.strip():
                continue
            zone = zones.get(line_no, timezone.utc)
            ts: datetime | None = None
            level: str | None = None
            message = text
            fields: dict[str, Any] = {}
            if m := LOGURU.match(text):
                ts = datetime.strptime(m.group(1)[:26], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=zone)
                level, fields["where"], message = m.group(2), m.group(3), m.group(4)
            elif m := SUPERVISORD.match(text):
                ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=zone)
                level, message = m.group(3), m.group(4)
            elif m := ISO_Z.match(text):
                ts, message = parse_iso(m.group(1)), m.group(2)
            elif WERKZEUG.match(text):
                naive = naive_time(text)
                ts = naive.replace(tzinfo=zone) if naive else None
            elif m := FRP.match(text):
                ts = datetime.strptime(m.group(1)[:26], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=zone)
                level, message = m.group(2), m.group(3)
            elif m := LWS.match(text):
                ts = datetime.strptime(m.group(1), "%Y/%m/%d %H:%M:%S").replace(tzinfo=zone)
                level, message = m.group(2), m.group(3)
            elif text.startswith("{") and (record := _json_line(text)) is not None:
                # JSON log lines (the Sharing service's web server, the Screen's stream server).
                level = str(record["level"]) if record.get("level") else None
                message = str(record.get("msg") or record.get("message") or "")
                if isinstance(record.get("ts"), (int, float)):
                    ts = datetime.fromtimestamp(record["ts"], tz=timezone.utc)
                elif isinstance(record.get("time"), str):
                    ts = parse_iso(record["time"])
                fields = {k: v for k, v in record.items() if k not in ("level", "ts", "time", "msg", "message")}
            elif m := ZEROLOG.match(text):
                level, message = m.group(1), m.group(2)
            elif m := LETTER_LEVEL.match(text):
                level, message = m.group(1), m.group(2)
            elif m := LOGURU_NO_TS.match(text):
                level, fields["where"], message = m.group(1), m.group(2), m.group(3)
            if level is not None and level.upper() not in LEVEL_WORDS:
                level = None
            parsed.append((line_no, raw_line, ts, level, message, fields))
        # Lines with no time of their own (banners, tracebacks) sit at the time of the line before
        # them, or the first timed line after them; the sample marks them so.
        known = [p[2] for p in parsed if p[2] is not None]
        last: datetime | None = known[0] if known else mtime
        for line_no, raw_line, ts, level, message, fields in parsed:
            if ts is None:
                ts = last or mtime
                fields = {**fields, "time_from_neighbour": True}
            last = ts
            b.add(ts=ts, source=program, source_kind=kind, level=level, message=message, raw=raw_line,
                  origin={"path": str(path), "line": line_no}, actor=None, stream=stream, fields=fields)


def read_jsonl(path: Path) -> list[tuple[int, str, dict[str, Any]]]:
    out: list[tuple[int, str, dict[str, Any]]] = []
    if not path.exists():
        return out
    for n, line in enumerate(path.read_text(errors="replace").splitlines(), start=1):
        try:
            out.append((n, line, json.loads(line)))
        except json.JSONDecodeError:
            continue
    return out


def _json_line(text: str) -> dict[str, Any] | None:
    try:
        record = json.loads(text)
    except json.JSONDecodeError:
        return None
    return record if isinstance(record, dict) and "level" in record else None


def kv(record: dict[str, Any], keys: list[str]) -> str:
    """A structured record's own fields, as written, in key=value form."""
    return " ".join(f"{k}={record[k]}" for k in keys if record.get(k) not in (None, ""))


def read_agents(b: Builder) -> list[dict[str, Any]]:
    try:
        result = subprocess.run(["uv", "run", "--no-sync", "mngr", "list", "--format", "json"], capture_output=True,
                                text=True, timeout=120, check=False)
        agents = json.loads(result.stdout).get("agents", [])
    except (subprocess.SubprocessError, json.JSONDecodeError):
        agents = []
    for path in (MNGR_DIR / "preserved").glob("*--agent-*"):
        name, _, agent_id = path.name.rpartition("--")
        b.agent_names.setdefault(agent_id, name.replace("-", " "))
        for task in Path("data/.tasks/launch-task").glob(f"{name}/task.md"):
            if m := re.search(r"^lead_agent: (\S+)", task.read_text(), re.M):
                b.agent_leads.setdefault(agent_id, m.group(1))
    for a in agents:
        labels = a.get("labels", {})
        title = labels.get("display_name") or a["name"]
        b.agent_names[a["id"]] = title.replace("-", " ") if title == a["name"] else title
        if lead := labels.get("lead_agent"):
            b.agent_leads[a["id"]] = lead
    return agents


CHANGE_TOOLS = {"Edit", "Write", "NotebookEdit"}
READ_ONLY_CMDS = re.compile(r"^\s*(cat|ls|grep|find|head|tail|sed -n|wc|git (log|status|show|diff)|tk |echo|curl -s)")


def read_message_authors() -> dict[str, dict[str, str]]:
    """The chat app's record of who sent each message, keyed by the message text's hash."""
    authors: dict[str, dict[str, str]] = {}
    for path in Path("data/.apps/chat/chats").glob("*/authors.jsonl"):
        for _, _, d in read_jsonl(path):
            if d.get("text_sha256") and d.get("author"):
                authors[d["text_sha256"]] = {"kind": "person", "id": str(d["author"]), "name": str(d.get("display_name") or d["author"])}
    return authors


def read_transcripts(b: Builder) -> None:
    """Agent conversations: messages and tool calls, each shown with the agent's own words. Who sent a
    message comes from the chat app's author record, or the task brief's own lead-agent line; when
    neither names anyone, the message has no actor."""
    authors = read_message_authors()
    for path in MNGR_DIR.glob("*/*/events/*/common_transcript/events.jsonl"):
        if "/events/logs/" in str(path):
            continue
        agent_id = path.parts[path.parts.index("events") - 1].split("--")[-1]
        actor = b.agent_actor(agent_id)
        lead = b.agent_leads.get(agent_id)
        for n, line, d in read_jsonl(path):
            if d.get("type") != "step" or "timestamp" not in d:
                continue
            ts = parse_iso(d["timestamp"])
            origin = {"path": str(path), "line": n}
            text = str(d.get("message") or "")
            if d.get("source") == "user":
                if not text.strip() or text.startswith("<"):
                    continue
                if lead and text.startswith("---") and f"lead_agent: {lead}" in text:
                    sender: dict[str, str] | None = b.agent_actor(lead)
                else:
                    sender = authors.get(hashlib.sha256(text.encode()).hexdigest())
                b.add(ts=ts, source="chat", source_kind="agent", level=None, category="activity", event_type="message",
                      message=text.strip().splitlines()[0], raw=line, origin=origin, actor=sender,
                      agent_id=agent_id, chat_id=agent_id)
                continue
            if d.get("source") != "agent":
                continue
            if text.strip():
                b.add(ts=ts, source="agent", source_kind="agent", level=None, category="activity", event_type="reply",
                      message=text.strip().splitlines()[0], raw=line, origin=origin, actor=actor, agent_id=agent_id)
            for call in d.get("tool_calls") or []:
                tool = call.get("function_name", "?")
                args = call.get("arguments") or {}
                if tool == "Bash":
                    message = str(args.get("description") or args.get("command", ""))
                else:
                    message = str(args.get("file_path") or args.get("skill") or args.get("url") or args.get("pattern")
                                  or args.get("query") or args.get("description") or "")
                writes = tool in CHANGE_TOOLS or (tool == "Bash" and not READ_ONLY_CMDS.match(str(args.get("command", ""))))
                b.add(ts=ts, source="agent", source_kind="agent", level=None, category="change" if writes else "activity",
                      event_type=tool, message=message.splitlines()[0] if message else "", raw=json.dumps(call),
                      origin=origin, actor=actor, agent_id=agent_id, fields={"tool": tool})


def read_git(b: Builder) -> None:
    result = subprocess.run(["git", "log", "--since=2026-11-25", "--format=%x1e%H%x1f%aI%x1f%an%x1f%ae%x1f%s",
                             "--name-status"], capture_output=True, text=True, check=False)
    for chunk in result.stdout.split("\x1e")[1:]:
        head, _, files = chunk.partition("\n")
        sha, date, author, email, subject = head.split("\x1f")
        if not email.startswith("agent-"):
            continue  # made upstream and brought in by an update, not done here
        agent_id = email.split("@")[0]
        changed = [ln.split("\t")[-1] for ln in files.strip().splitlines() if ln.strip()]
        b.add(ts=datetime.fromisoformat(date), source="history", source_kind="system", level=None, category="change",
              event_type="commit", message=subject, actor=b.agent_actor(agent_id), agent_id=agent_id,
              raw=f"commit {sha}\nAuthor: {author} <{email}>\nDate:   {date}\n\n    {subject}\n\n{files.strip()}",
              origin={"path": "git", "commit": sha}, fields={"commit": sha[:10], "files": changed[:50]})


def read_events(b: Builder) -> None:
    path = STATE_DIR / "system_interface/events/client_activity/events.jsonl"
    for n, line, d in read_jsonl(path):
        b.add(ts=parse_iso(d["timestamp"]), source="system_interface", source_kind="app", level=None,
              category="activity", event_type=d.get("type"), message=kv(d, ["app", "kind", "desktop_id", "window_id"]),
              raw=line, origin={"path": str(path), "line": n}, actor=None, fields={"client_id": d.get("client_id")})
    path = STATE_DIR / "routines/events/runs/events.jsonl"
    for n, line, d in read_jsonl(path):
        trigger = d.get("trigger", "")
        routine = d.get("routine_id")
        actor = None if trigger == "MANUAL" else {"kind": "routine", "id": f"routine:{routine}", "name": f"Routine: {routine}"}
        b.add(ts=parse_iso(d["timestamp"]), source="routines", source_kind="routine", level=None, category="activity",
              event_type=d.get("type"), message=kv(d, ["routine_id", "trigger", "outcome", "exit_code", "duration_seconds"]),
              raw=line, origin={"path": str(path), "line": n}, actor=actor)
    path = STATE_DIR / "oom_priority/events/shed.jsonl"
    for n, line, d in read_jsonl(path):
        b.add(ts=parse_iso(d["timestamp"]), source="earlyoom", source_kind="service", level=None, category="log",
              event_type=d.get("type"), message=kv(d, ["comm", "pid", "vm_rss_kib", "agent_name", "ordering"]),
              raw=line, origin={"path": str(path), "line": n}, actor=None)
    for path in MNGR_DIR.glob("agents/*/events/backup/events.jsonl"):
        for n, line, d in read_jsonl(path):
            extra = [k for k in d if k not in ("timestamp", "type", "event_id", "source")][:4]
            b.add(ts=parse_iso(d["timestamp"]), source="host-backup", source_kind="service", level=d.get("level"),
                  event_type=d.get("type"), message=kv(d, extra), raw=line, origin={"path": str(path), "line": n},
                  actor=None)


TEAMMATES = [
    {"kind": "person", "id": "user:dana", "name": "Dana Okafor"},
    {"kind": "person", "id": "user:sam", "name": "Sam Reyes"},
    {"kind": "agent", "id": "visitor:priya-agent", "name": "Priya's agent (visiting)"},
]


def add_synthetic_teammates(b: Builder) -> None:
    """Made-up collaborators in the proposed audit-event format, so the sample shows a shared workspace."""
    base = datetime.now(LOCAL_TZ).replace(hour=9, minute=5, second=0, microsecond=0)
    dana, sam, priya = TEAMMATES
    script = [
        (0, dana, "change", "share.enable", "app:articles"),
        (11, dana, "change", "routine.change", "routine:articles-morning-fetch schedule=06:30"),
        (42, sam, "activity", "chat.message", "chat:Main"),
        (70, priya, "activity", "file.read", "file:data/reports/q4-reading-list.md"),
        (71, priya, "activity", "credential.use", "service:google-drive"),
        (73, priya, "change", "file.write", "file:data/reports/q4-reading-list.md"),
        (125, dana, "change", "share.grant", "user:sam permission=routines.run"),
        (141, sam, "change", "file.delete", "file:data/uploads/old-export.csv"),
        (260, dana, "change", "share.disable", "app:articles"),
    ]
    for minutes, actor, category, action, target in script:
        ts = base + timedelta(minutes=minutes)
        record = {"timestamp": iso(ts), "type": "audit", "level": "INFO", "actor": actor["id"], "action": action,
                  "target": target}
        b.add(ts=ts, source="audit", source_kind="audit", level="INFO", category=category, event_type=action,
              message=f"actor={actor['id']} action={action} target={target}", raw=json.dumps(record),
              origin={"path": "(made up for the sample)"}, actor=actor, fields={"synthetic": True})


def build(data_dir: Path) -> None:
    """Read this workspace's records and write the sample timeline under ``data_dir``."""
    out_dir = data_dir / "snapshot"
    out_dir.mkdir(parents=True, exist_ok=True)
    b = Builder()
    read_agents(b)
    read_supervisor_logs(b)
    read_transcripts(b)
    read_git(b)
    read_events(b)
    add_synthetic_teammates(b)
    b.entries.sort(key=lambda e: e["ts"])
    with (out_dir / "entries.jsonl").open("w") as fh:
        for e in b.entries:
            fh.write(json.dumps(e) + "\n")
    meta = {"taken_at": iso(datetime.now(timezone.utc)), "count": len(b.entries), "made_up_people": TEAMMATES}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    logger.info("Wrote {} entries to {}", len(b.entries), out_dir)


def main() -> None:
    build(Path(os.environ.get("LOGS_DATA_DIR", "data/.apps/logs")))


if __name__ == "__main__":
    main()
