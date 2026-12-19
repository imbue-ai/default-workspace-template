"""The first-run provider step: whether the workspace still owes its owner the "pick your AI" page.

Imbue Studio's first run ends inside the workspace, on a full-window page that asks which AI provider to
connect before the desktop is shown (specs/ftue-onboarding-v2 in mngr). A first-run seed marks the step
pending; the page's Skip or Next finishes it, and it is never shown again. The page notes when it is first on
screen, so a provider connected before then (by an agent or a script) can end the step in its place
(``AgentManager.settle_first_run_provider_step``). The mark is one small file beside the chat records, so it
survives a restart of this app.
"""

import json
from pathlib import Path
from typing import Final

from loguru import logger

PROVIDER_STEP_FILENAME: Final[str] = "first_run_provider_step.json"
_IS_DONE_KEY: Final[str] = "is_done"
_IS_SHOWN_KEY: Final[str] = "is_shown"


def _write(root: Path, is_done: bool, is_shown: bool) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = root / PROVIDER_STEP_FILENAME
    temp_path = path.with_suffix(".json.tmp")
    temp_path.write_text(json.dumps({_IS_DONE_KEY: is_done, _IS_SHOWN_KEY: is_shown}), encoding="utf-8")
    temp_path.replace(path)


def _read(root: Path) -> dict[str, object] | None:
    """The step's file as written, or None when it is absent or unreadable."""
    path = root / PROVIDER_STEP_FILENAME
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.opt(exception=e).warning("Ignored an unreadable first-run file at {}", path)
        return None
    return raw if isinstance(raw, dict) else None


def mark_provider_step_pending(root: Path) -> None:
    """Owe the page; a step already finished stays finished."""
    if not (root / PROVIDER_STEP_FILENAME).exists():
        _write(root, is_done=False, is_shown=False)


def finish_provider_step(root: Path) -> None:
    _write(root, is_done=True, is_shown=False)


def note_provider_step_shown(root: Path) -> bool:
    """The page is on the owner's screen. Only a step still owed records it; answers whether this one did."""
    if not is_provider_step_pending(root):
        return False
    _write(root, is_done=False, is_shown=True)
    return True


def is_provider_step_pending(root: Path) -> bool:
    """Whether the page is still owed. An absent file is a workspace that never had a first run, and an
    unreadable one is treated as finished: the page must never come back on a workspace already in use."""
    raw = _read(root)
    return raw is not None and raw.get(_IS_DONE_KEY) is False


def was_provider_step_shown(root: Path) -> bool:
    """Whether the page has been on the owner's screen while it was owed."""
    raw = _read(root)
    return raw is not None and raw.get(_IS_SHOWN_KEY) is True
