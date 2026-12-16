"""Reading a chat's helpers (Claude's sub-agents): the replies mngr's agent history leaves out.

A helper a reply starts writes its own session file, ``<config dir>/projects/<work dir>/<session id>/subagents/
<helper id>.jsonl``, beside the session that started it. Its replies spend the same plan limits as the chat's, and the
chat card already counts them, so the page reads them too, with the chat's rule: one reply per API response id,
counted in the four buckets (new input, cache write, cache read, output). Only ids, times, models and token counts are
kept; none of the text is.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from usage.agents import AgentDir, StepUsage, normalize_timestamp
from usage.data_types import count_of

SESSION_ID_FILE: Final = "claude_session_id"
SESSION_HISTORY_FILE: Final = "claude_session_id_history"
ENV_FILE: Final = "env"
CONFIG_DIR_VARIABLE: Final = "CLAUDE_CONFIG_DIR"
# A model name the transcript gives for notices Claude writes itself, not a model that ran.
_NOT_A_MODEL: Final = frozenset({"<synthetic>", "unknown", ""})


def default_config_roots() -> tuple[Path, ...]:
    """Where signed-in accounts keep their Claude files: one folder per account, and the default folder."""
    home = Path(os.environ.get("HOME") or Path.home())
    accounts = home / ".minds" / "accounts"
    folders = (
        sorted(path for path in accounts.iterdir() if path.is_dir())
        if accounts.is_dir()
        else []
    )
    return (*folders, home / ".claude")


def session_ids_of(agent: AgentDir) -> tuple[str, ...]:
    """Every Claude session the agent has run, oldest first (its history file, then the current one)."""
    found: list[str] = []
    for name in (SESSION_HISTORY_FILE, SESSION_ID_FILE):
        try:
            text = (agent.path / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            parts = line.split()
            if parts and parts[0] not in found:
                found.append(parts[0])
    return tuple(found)


def config_dir_of(agent: AgentDir) -> Path | None:
    """The account folder the agent ran under, from its environment file; None when it keeps none."""
    try:
        text = (agent.path / ENV_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == CONFIG_DIR_VARIABLE and value.strip():
            return Path(value.strip().strip("'\""))
    return None


def helper_files(agent: AgentDir, roots: tuple[Path, ...]) -> list[Path]:
    """The helper session files of every session the agent has run, in a stable order.

    Each session is looked for in the agent's own account folder first, and in every other account folder only when
    that one does not hold it: an agent that moved accounts ran its earlier sessions under another folder. A removed
    agent keeps no environment file, so every account folder is searched (a session id is unique, so a hit is the
    right one).
    """
    own = config_dir_of(agent)
    own_roots = (own,) if own is not None and own.is_dir() else ()
    other_roots = tuple(root for root in roots if root not in own_roots)
    found: list[Path] = []
    for session_id in session_ids_of(agent):
        in_own = _session_helper_files(own_roots, session_id)
        found.extend(in_own or _session_helper_files(other_roots, session_id))
    return found


def _session_helper_files(roots: tuple[Path, ...], session_id: str) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        projects = root / "projects"
        if projects.is_dir():
            found.extend(sorted(projects.glob(f"*/{session_id}/subagents/*.jsonl")))
    return found


def helper_usage(
    event: dict[str, Any], agent_id: str, path: Path, observed_at: datetime
) -> StepUsage | None:
    """The counted reply a helper's session line is, or None when it is not one.

    Counted: an ``assistant`` line whose ``message`` carries an API response id and a ``usage``. Several lines share
    one response id (one per content block) and say the same thing, so they are keyed by the id and count once.
    """
    if event.get("type") != "assistant":
        return None
    message = event.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
        return None
    message_id = message.get("id")
    key = (
        message_id if isinstance(message_id, str) and message_id else event.get("uuid")
    )
    if not isinstance(key, str) or not key:
        return None
    usage = message["usage"]
    new_input = count_of(usage.get("input_tokens"))
    cache_write = count_of(usage.get("cache_creation_input_tokens"))
    cache_read = count_of(usage.get("cache_read_input_tokens"))
    output = count_of(usage.get("output_tokens"))
    is_reported = new_input is not None or output is not None
    model = message.get("model")
    ts, ts_estimated = normalize_timestamp(event.get("timestamp"), observed_at)
    raw = {
        "message_id": message_id,
        "uuid": event.get("uuid"),
        "helper": event.get("agentId"),
        "timestamp": event.get("timestamp"),
        "model": model,
        "usage": {
            "input_tokens": usage.get("input_tokens"),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens"),
            "output_tokens": usage.get("output_tokens"),
        },
    }
    return StepUsage(
        source_key=f"{agent_id}:{key}",
        ts=ts,
        ts_estimated=ts_estimated,
        sidechain=True,
        model=model if isinstance(model, str) and model not in _NOT_A_MODEL else None,
        input_uncached=new_input if is_reported else None,
        cache_read=(cache_read or 0) if is_reported else None,
        cache_write=(cache_write or 0) if is_reported else None,
        output=output if is_reported else None,
        cost_usd=None,
        raw_ref=json.dumps(
            {"path": str(path), "message_id": message_id, "uuid": event.get("uuid")}
        ),
        raw_json=json.dumps(raw, separators=(",", ":")),
    )
