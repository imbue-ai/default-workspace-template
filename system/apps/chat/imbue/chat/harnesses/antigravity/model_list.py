"""The models an agy account offers, read from that account's own agy.

There is no list to keep in the repo. agy downloads it from Google on every start and every six
minutes while it runs, it differs by plan, and Google changes it with no agy release.

Two commands answer:

* ``agy --output-format json models`` lists, under ``command.data.models``, an ``{id, label}`` for
  each model the account can USE (a model its plan locks is left out, though the interactive
  ``/model`` shows it dimmed). A model with an adjustable effort has one entry per level:
  ``gemini-4-hydrogen-high`` / ``Gemini 4 Hydrogen (High)``.
* ``agy --model <slug> -p /effort --output-format json`` reports whether a model's effort is
  adjustable, its levels, and -- asked of the bare base slug -- the level it starts at. It runs no
  turn and spends no quota. An unknown slug exits non-zero.

The list belongs to the account, not the agent, so both are asked as the account: its folder is the
``HOME`` an agy signed in as it runs under, and an agent's own home only links to that account's
credential. Each takes three to five seconds (two sequential calls to Google), so a fetch runs in
the background and its raw output is kept with agy's own state in the account folder; the picker
reads the last fetch while the next one runs.

Both commands run agy's ``statusLine`` command, as a session does. Every run here clears
``statusLine`` for that run alone (``--settings`` is never saved), so nothing the account's agents
share is touched. Neither command runs a hook, and neither writes ``settings.json``.

An account on a Gemini API key is asked on that key (``gemini_key_cli_env`` and
``gemini_key_session_settings``): agy then lists the Gemini API's models from its own binary, with
no call to Google, and says nothing about whether the key is valid.
"""

import json
import os
import re
import threading
import time
from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final

from ai_integration.harnesses.antigravity.runner import AGY_CREDENTIAL_ENVIRONMENT_VARIABLES
from loguru import logger
from pydantic import Field
from pydantic import ValidationError

from imbue.chat.harnesses.antigravity.account_binding import AntigravityAccountBinding
from imbue.chat.harnesses.antigravity.account_binding import gemini_key_cli_env
from imbue.chat.harnesses.antigravity.account_binding import gemini_key_session_settings
from imbue.chat.harnesses.model import EffortChoice
from imbue.chat.harnesses.model import ModelOption
from imbue.concurrency_group.concurrency_group import ConcurrencyExceptionGroup
from imbue.concurrency_group.concurrency_group import ConcurrencyGroup
from imbue.concurrency_group.errors import ConcurrencyGroupError
from imbue.concurrency_group.errors import ProcessError
from imbue.concurrency_group.subprocess_utils import run_local_command_modern_version
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.mngr.utils.file_utils import atomic_write
from imbue.mngr_antigravity.antigravity_config import get_antigravity_cli_dir

_AGY_MODEL_LIST_FILENAME: Final[str] = "minds_agy_model_list.json"

_SESSION_SETTINGS: Final[dict[str, object]] = {"statusLine": None}
_AGY_COMMAND_TIMEOUT_SECONDS: Final[float] = 60.0
_SLOW_FETCH_WARNING_SECONDS: Final[float] = 30.0
# How long a picker waits for an account's first fetch, which may be queued behind another account's.
_FIRST_FETCH_WAIT_SECONDS: Final[float] = 30.0
_PICKER_REFRESH_MIN_AGE: Final[timedelta] = timedelta(minutes=1)
# The display name's trailing parenthesised level, e.g. "Gemini 4 Hydrogen (XHigh)".
_LEVEL_SUFFIX_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(?P<base>.+) \((?P<level>[^()]+)\)$")
# The levels ``agy --help`` documents for ``--effort``. Only these name an effort in a model's name:
# "Orchestrator (Neon)" is a model of its own, not Orchestrator at a "neon" level.
_AGY_EFFORT_LEVELS: Final[frozenset[str]] = frozenset(("low", "medium", "high", "xhigh", "max"))


class AgyModelListError(RuntimeError):
    """agy could not list the models of the home it was asked as."""


class AgyListedModel(FrozenModel):
    """One model ``agy models`` lists."""

    slug: str = Field(description="What ``--model`` and ``/model`` take")
    label: str = Field(description="agy's display name, which its status line reports")


class AgyEffortReport(FrozenModel):
    """agy's answer to ``/effort`` for one model."""

    is_adjustable: bool = Field(description="Whether the model's effort can be changed")
    current: str | None = Field(description="The level the asked slug runs at")
    available: tuple[str, ...] = Field(description="The levels ``/effort`` offers, in agy's order")


class AgyModelFamily(FrozenModel):
    """The ``agy models`` rows that are one model at different effort levels, or a single row."""

    base_slug: str = Field(description="The slug with any level suffix removed")
    base_label: str = Field(description="The display name with any level suffix removed")
    rows: tuple[AgyListedModel, ...] = Field(description="The rows, in agy's order")
    # Each row's level, lower case as agy's slugs spell it; empty for a row with no level suffix.
    levels: tuple[str, ...] = Field(description="Each row's level, in the order of ``rows``")


class AgyModelListSnapshot(FrozenModel):
    """One fetch's raw agy output, kept so a change to the parsing needs no new fetch."""

    models_output: str = Field(description="Standard output of ``agy --output-format json models``")
    effort_output_by_slug: dict[str, str] = Field(
        description="Standard output of each ``/effort`` probe that succeeded, by the slug it asked about"
    )
    fetched_at: datetime = Field(description="When the fetch finished")


def _command_data(output: str, command_name: str) -> dict[str, object] | None:
    """The ``command.data`` of an agy ``--output-format json`` result for ``command_name``, or None."""
    try:
        payload = json.loads(output)
    except json.JSONDecodeError as e:
        logger.warning("Ignoring agy {} output that is not JSON ({}): {!r}", command_name, e, output[:200])
        return None
    command = payload.get("command") if isinstance(payload, dict) else None
    data = command.get("data") if isinstance(command, dict) and command.get("name") == command_name else None
    return data if isinstance(data, dict) else None


def parse_agy_models_output(output: str) -> tuple[AgyListedModel, ...]:
    """The models ``agy --output-format json models`` listed, skipping any entry not shaped like one."""
    data = _command_data(output, "models")
    entries = data.get("models") if data is not None else None
    if not isinstance(entries, list):
        return ()
    return tuple(
        AgyListedModel(slug=entry["id"], label=entry["label"])
        for entry in entries
        if isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and entry["id"]
        and isinstance(entry.get("label"), str)
        and entry["label"]
    )


def parse_agy_effort_output(output: str) -> AgyEffortReport | None:
    """The report a ``/effort --output-format json`` run printed, or None when it printed none."""
    data = _command_data(output, "effort")
    is_adjustable = data.get("adjustable") if data is not None else None
    if data is None or not isinstance(is_adjustable, bool):
        return None
    available = data.get("available")
    current = data.get("current")
    return AgyEffortReport(
        is_adjustable=is_adjustable,
        current=current if isinstance(current, str) and current else None,
        available=tuple(level for level in available if isinstance(level, str)) if isinstance(available, list) else (),
    )


def _split_level_suffix(row: AgyListedModel) -> tuple[str, str, str] | None:
    """``(base slug, base label, level)`` when the slug and the display name end in the same effort level."""
    match = _LEVEL_SUFFIX_PATTERN.match(row.label)
    if match is None:
        return None
    level = match.group("level").lower()
    if level not in _AGY_EFFORT_LEVELS or not row.slug.endswith(f"-{level}"):
        return None
    return row.slug.removesuffix(f"-{level}"), match.group("base"), level


def group_agy_models(rows: Sequence[AgyListedModel]) -> tuple[AgyModelFamily, ...]:
    """Gather rows that name one model at several levels, keeping agy's order of first appearance."""
    rows_by_key: dict[tuple[str, str], list[tuple[AgyListedModel, str]]] = {}
    for row in rows:
        split = _split_level_suffix(row)
        key = (split[0], split[1]) if split is not None else (row.slug, row.label)
        rows_by_key.setdefault(key, []).append((row, split[2] if split is not None else ""))
    return tuple(
        AgyModelFamily(
            base_slug=base_slug,
            base_label=base_label,
            rows=tuple(row for row, _ in members),
            levels=tuple(level for _, level in members),
        )
        for (base_slug, base_label), members in rows_by_key.items()
    )


def _family_options(family: AgyModelFamily, report: AgyEffortReport | None) -> tuple[ModelOption, ...]:
    """The picker entries for one family: one model with an effort control, or one entry per row.

    The family is one model when agy says its effort is adjustable, or -- when the probe told us
    nothing -- when it lists the model at more than one level. Its name is the display name without
    the level, which is what the status line records for a model whose effort is adjustable. Any
    other row is a model of its own, named as agy names it.
    """
    listed_levels = tuple(level for level in family.levels if level)
    is_one_model = bool(listed_levels) and (report.is_adjustable if report is not None else len(listed_levels) > 1)
    if not is_one_model:
        return tuple(
            ModelOption(
                id=row.slug, label=row.label, harness_reported_model_id=row.label, efforts=(), supports_fast=False
            )
            for row in family.rows
        )
    # Only a level agy lists a slug for can be switched to; agy's /effort order wins, as it runs low to high.
    agy_order = report.available if report is not None else ()
    ordered_levels = tuple(level for level in agy_order if level in listed_levels) + tuple(
        level for level in listed_levels if level not in agy_order
    )
    default_effort = report.current if report is not None and report.current in ordered_levels else None
    return (
        ModelOption(
            id=family.base_slug,
            label=family.base_label,
            harness_reported_model_id=family.base_label,
            efforts=tuple(EffortChoice(level=level) for level in ordered_levels),
            default_effort=default_effort,
            supports_fast=False,
        ),
    )


def agy_model_list_to_options(snapshot: AgyModelListSnapshot) -> tuple[ModelOption, ...]:
    """The picker's entries for one fetch, in agy's order."""
    options: list[ModelOption] = []
    for family in group_agy_models(parse_agy_models_output(snapshot.models_output)):
        effort_output = snapshot.effort_output_by_slug.get(family.base_slug)
        report = parse_agy_effort_output(effort_output) if effort_output is not None else None
        options.extend(_family_options(family, report))
    return tuple(options)


def _agy_environment(home_dir: Path) -> dict[str, str]:
    """The environment of a run as ``home_dir``; on the account's Gemini API key, without the variables that would
    point agy at another credential or Cloud project in place of that key."""
    gemini_key_env = gemini_key_cli_env(home_dir)
    inherited = {
        name: value
        for name, value in os.environ.items()
        if not gemini_key_env or name not in AGY_CREDENTIAL_ENVIRONMENT_VARIABLES
    }
    return {**inherited, **AntigravityAccountBinding().cli_env(home_dir), **gemini_key_env}


def _session_settings(home_dir: Path) -> str:
    """The ``--settings`` value of a run as ``home_dir``, which is on the account's Gemini API key when it holds one."""
    return json.dumps({**_SESSION_SETTINGS, **gemini_key_session_settings(home_dir)})


def _list_agy_models(home_dir: Path) -> str:
    """Standard output of ``agy models`` run as ``home_dir``; raises ``AgyModelListError``."""
    try:
        finished = run_local_command_modern_version(
            command=["agy", "--settings", _session_settings(home_dir), "--output-format", "json", "models"],
            is_checked=False,
            timeout=_AGY_COMMAND_TIMEOUT_SECONDS,
            cwd=home_dir,
            env=_agy_environment(home_dir),
            name="agy model list",
        )
    except ProcessError as e:
        raise AgyModelListError(f"could not run agy models as {home_dir}: {e}") from e
    if finished.is_timed_out:
        raise AgyModelListError(f"agy models timed out as {home_dir}")
    if finished.returncode != 0:
        raise AgyModelListError(
            f"agy models exited {finished.returncode} as {home_dir}: {(finished.stderr or '').strip()}"
        )
    return finished.stdout or ""


def _probe_agy_efforts(home_dir: Path, slugs: Sequence[str]) -> dict[str, str]:
    """Standard output of each ``/effort`` probe that succeeded, run side by side.

    A probe that fails leaves its model out rather than failing the fetch: the listing alone still
    names every model, and the options then do without that model's starting level.
    """
    output_by_slug: dict[str, str] = {}
    session_settings = _session_settings(home_dir)
    try:
        with ConcurrencyGroup(name="agy-effort-probes") as group:
            process_by_slug = {
                slug: group.run_process_in_background(
                    command=[
                        "agy",
                        "--settings",
                        session_settings,
                        "--model",
                        slug,
                        "-p",
                        "/effort",
                        "--output-format",
                        "json",
                    ],
                    timeout=_AGY_COMMAND_TIMEOUT_SECONDS,
                    is_checked_by_group=False,
                    cwd=home_dir,
                    env=_agy_environment(home_dir),
                    name=f"agy effort probe ({slug})",
                )
                for slug in slugs
            }
            for slug, process in process_by_slug.items():
                stdout, _ = process.wait_and_read()
                if process.returncode != 0:
                    logger.debug("agy /effort for {} exited {} as {}", slug, process.returncode, home_dir)
                    continue
                # Kept even when unreadable, so a parser fixed later can read it without a new fetch.
                output_by_slug[slug] = stdout
                if parse_agy_effort_output(stdout) is None:
                    logger.warning(
                        "agy /effort for {} printed no effort report as {}: {!r}", slug, home_dir, stdout[:200]
                    )
    except (ConcurrencyExceptionGroup, ConcurrencyGroupError, OSError) as e:
        logger.warning("Could not probe agy's effort levels as {}: {}", home_dir, e)
    return output_by_slug


def fetch_agy_model_list(home_dir: Path) -> AgyModelListSnapshot:
    """Ask the agy of ``home_dir`` which models it can use, and how each one's effort works."""
    started_at = time.monotonic()
    models_output = _list_agy_models(home_dir)
    families = group_agy_models(parse_agy_models_output(models_output))
    if not families:
        raise AgyModelListError(f"agy models listed no models as {home_dir}")
    effort_output_by_slug = _probe_agy_efforts(
        home_dir, [family.base_slug for family in families if any(family.levels)]
    )
    elapsed_seconds = time.monotonic() - started_at
    if elapsed_seconds > _SLOW_FETCH_WARNING_SECONDS:
        logger.warning("Listing agy's models as {} took {:.1f}s", home_dir, elapsed_seconds)
    return AgyModelListSnapshot(
        models_output=models_output,
        effort_output_by_slug=effort_output_by_slug,
        fetched_at=datetime.now(timezone.utc),
    )


def agy_model_list_path(home_dir: Path) -> Path:
    """Where the last fetch for ``home_dir`` is kept: beside agy's own state in that home."""
    return get_antigravity_cli_dir(home_dir) / _AGY_MODEL_LIST_FILENAME


def read_agy_model_list(home_dir: Path) -> AgyModelListSnapshot | None:
    """The last fetch kept for ``home_dir``, or None when there is none to read."""
    path = agy_model_list_path(home_dir)
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        logger.warning("Could not read agy's model list at {}: {}", path, e)
        return None
    try:
        return AgyModelListSnapshot.model_validate_json(content)
    except ValidationError as e:
        logger.warning("Ignoring an unreadable agy model list at {}: {}", path, e)
        return None


# One fetch at a time across every home: a fetch is several agy processes, and a server that starts
# with many agy chats would otherwise start them all at once.
_FETCH_SLOT: Final[threading.Lock] = threading.Lock()


class AgyModelList:
    """The model list of one agy home: the last fetch on disk, and the one fetch that may be running."""

    _home_dir: Path
    _fetch: Callable[[Path], AgyModelListSnapshot]
    _lock: threading.Lock
    _refresh_thread: threading.Thread | None

    @classmethod
    def build(cls, home_dir: Path, fetch: Callable[[Path], AgyModelListSnapshot]) -> "AgyModelList":
        self = cls.__new__(cls)
        self._home_dir = home_dir
        self._fetch = fetch
        self._lock = threading.Lock()
        self._refresh_thread = None
        return self

    def options(self) -> tuple[ModelOption, ...]:
        """The picker entries of the last fetch; empty before the first one has finished."""
        snapshot = read_agy_model_list(self._home_dir)
        return agy_model_list_to_options(snapshot) if snapshot is not None else ()

    def has_fetched(self) -> bool:
        return read_agy_model_list(self._home_dir) is not None

    def request_refresh(self) -> threading.Thread:
        """Start a fetch unless one is already running, and return the thread doing it."""
        with self._lock:
            running = self._refresh_thread
            if running is not None and running.is_alive():
                return running
            thread = threading.Thread(target=self._refresh, daemon=True, name=f"agy-model-list:{self._home_dir}")
            self._refresh_thread = thread
            thread.start()
            return thread

    def offer(self) -> tuple[ModelOption, ...]:
        """What a picker opening now shows: the last fetch while a new one runs, or the first fetch, awaited.

        A fetch younger than a minute is not repeated, so opening the picker again and again does not
        start agy again and again.
        """
        snapshot = read_agy_model_list(self._home_dir)
        if snapshot is None:
            self.request_refresh().join(timeout=_FIRST_FETCH_WAIT_SECONDS)
            return self.options()
        if datetime.now(timezone.utc) - snapshot.fetched_at > _PICKER_REFRESH_MIN_AGE:
            self.request_refresh()
        return agy_model_list_to_options(snapshot)

    def _refresh(self) -> None:
        try:
            with _FETCH_SLOT:
                snapshot = self._fetch(self._home_dir)
        except AgyModelListError as e:
            logger.warning("Kept the previous agy model list: {}", e)
            return
        try:
            atomic_write(agy_model_list_path(self._home_dir), snapshot.model_dump_json())
        except OSError as e:
            logger.warning("Could not save agy's model list in {}: {}", self._home_dir, e)


_MODEL_LIST_BY_HOME: Final[dict[Path, AgyModelList]] = {}
_MODEL_LIST_GUARD: Final[threading.Lock] = threading.Lock()


def get_agy_model_list(home_dir: Path) -> AgyModelList:
    """The one model list of ``home_dir`` in this process, so every caller shares its running fetch."""
    with _MODEL_LIST_GUARD:
        return _MODEL_LIST_BY_HOME.setdefault(home_dir, AgyModelList.build(home_dir, fetch_agy_model_list))
