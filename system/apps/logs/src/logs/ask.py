"""Turn a plain-language question into an exact timeline filter.

The agent only translates: it never sees or picks entries. The store applies the filter it
writes, so what the user gets back is complete and reproducible, and the filter itself is shown
to them. Answers are cached per question under DATA_DIR so a repeated question is instant.
"""

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from logs.claude_p import claude_p_completion
from logs.snapshot import workspace_time_zone
from logs.store import LogFilter, Store

class TranslationError(ValueError):
    """The assistant's answer could not be read as a filter."""


ASK_MODEL = "claude-haiku-5-5"
USER_TZ = workspace_time_zone()

SYSTEM = """You translate a question about a workspace's activity log into a JSON filter.
You never answer the question yourself; a database applies your filter and shows every match,
exactly as each program wrote it.

Reply with ONLY a JSON object, no prose, with exactly these keys:
{
  "filter": {
    "sources": [], "source_kinds": [], "actor_ids": [], "actor_kinds": [], "levels": [],
    "problems_only": false, "categories": [], "event_types": [], "since": null, "until": null, "text": null
  },
  "readback": "one plain sentence restating exactly what the filter selects",
  "unsure": null
}
Rules:
- Every list means "any of"; leave a list empty to not restrict on it.
- Use ONLY values from the catalog below (source names, actor ids, event types, levels). Never invent one.
- since/until are ISO 8601 UTC strings ("2026-12-01T22:00:00Z"); until is exclusive. Convert from the
  user's time zone. "yesterday", "this morning", "today" are relative to NOW in the user's time zone.
- levels are severities exactly as programs wrote them (see catalog); "none" selects lines with no
  severity. "problems", "errors or warnings" -> problems_only true. "errors" alone -> the error-like levels.
- categories: "change" = something was changed by a person or agent (file edits and writes, commands
  that modify, saved changes, settings, sharing); "activity" = someone did something that changes
  nothing (messages, reading, using a window, routine runs); "log" = programs' own output.
- A question about what a person or agent DID usually wants categories ["change","activity"].
- An app the user names usually maps to its source name; when they ask what an app "did", don't
  restrict actor. When they name a person or agent, use actor_ids.
- "text" is a case-insensitive substring of the line's text; use it for a specific word that no other
  field can express (e.g. a program name inside supervisor lines: "exited: articles").
- If part of the question can't be expressed, put a short plain explanation in "unsure" and filter
  on the rest. The readback must describe only what the filter really does.
- The readback is for a non-technical reader: plain words, the names people see (labels, not ids),
  times in the user's time zone written like "Dec 1, 12:00-6:00pm". No mention of fields or filters.
"""


def catalog(store: Store) -> str:
    sources = sorted({(e["source"], e["source_label"], e["source_kind"]) for e in store.entries})
    actors: dict[str, tuple[str, str]] = {}
    types: set[str] = set()
    levels: set[str] = set()
    for e in store.entries:
        if e["actor"]:
            actors[e["actor"]["id"]] = (e["actor"]["name"], e["actor"]["kind"])
        if e["event_type"]:
            types.add(e["event_type"])
        if e["level"]:
            levels.add(e["level"])
    lines = ["SOURCES (name: label, kind):"] + [f"- {n}: {lbl} ({k})" for n, lbl, k in sources]
    lines += ["ACTORS (id: name, kind):"] + [f"- {i}: {n} ({k})" for i, (n, k) in sorted(actors.items())]
    lines += ["EVENT TYPES:"] + [f"- {t}" for t in sorted(types)]
    lines += ["LEVELS AS WRITTEN: " + ", ".join(sorted(levels)) + ", none"]
    lines += [f"LOG SPAN: {store.entries[0]['ts']} to {store.entries[-1]['ts']}"]
    return "\n".join(lines)


_cache_lock = threading.Lock()


def _cache_path(data_dir: Path) -> Path:
    return data_dir / "ask_cache.json"


def translate(question: str, store: Store, data_dir: Path) -> dict[str, Any]:
    key = re.sub(r"\s+", " ", question.strip().lower())
    with _cache_lock:
        cache = json.loads(_cache_path(data_dir).read_text()) if _cache_path(data_dir).exists() else {}
    if key in cache:
        return {**cache[key], "cached": True}
    now = datetime.fromisoformat(store.meta["taken_at"].replace("Z", "+00:00")).astimezone(USER_TZ)
    prompt = (
        f"NOW: {now.isoformat()} (user's time zone {USER_TZ.key}; {now.strftime('%A')})\n\n"
        f"{catalog(store)}\n\nQUESTION: {question.strip()}"
    )
    result = claude_p_completion(prompt, system=SYSTEM, model=ASK_MODEL)
    text = result.text.strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise TranslationError(f"The translator did not return a filter: {text[:200]}")
    data = json.loads(match.group(0))
    raw_filter = {k: v for k, v in (data.get("filter") or {}).items() if k in LogFilter.model_fields}
    log_filter, dropped = sanitize(LogFilter(**raw_filter), store)
    answer = {
        "filter": log_filter.model_dump(),
        "readback": str(data.get("readback") or ""),
        "unsure": data.get("unsure") or None,
        "dropped": dropped,
        "model": ASK_MODEL,
        "cost_usd": result.cost_usd,
        "translated_at": datetime.now(timezone.utc).isoformat(),
    }
    with _cache_lock:
        cache = json.loads(_cache_path(data_dir).read_text()) if _cache_path(data_dir).exists() else {}
        cache[key] = answer
        data_dir.mkdir(parents=True, exist_ok=True)
        _cache_path(data_dir).write_text(json.dumps(cache, indent=2))
    return {**answer, "cached": False}


def sanitize(f: LogFilter, store: Store) -> tuple[LogFilter, list[str]]:
    """Drop any value the store doesn't know, and say so, rather than silently matching nothing."""
    known_sources = {e["source"] for e in store.entries}
    known_actors = {e["actor"]["id"] for e in store.entries if e["actor"]}
    known_types = {e["event_type"] for e in store.entries if e["event_type"]}
    dropped: list[str] = []

    def keep(values: list[str], known: set[str], what: str) -> list[str]:
        out = [v for v in values if v in known]
        dropped.extend(f"{what} '{v}'" for v in values if v not in known)
        return out

    return f.model_copy(update={
        "sources": keep(f.sources, known_sources, "source"),
        "actor_ids": keep(f.actor_ids, known_actors, "actor"),
        "event_types": keep(f.event_types, known_types, "event type"),
    }), dropped
