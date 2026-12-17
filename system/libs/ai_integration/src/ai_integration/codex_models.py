"""The models a codex account offers, asked of a codex bound to its folder and kept beside it, and the one a completion runs on."""

import contextlib
import json
import os
import re
import selectors
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_integration.data_types import AIEffort
from ai_integration.effort import NO_EFFORT_VALUE
from ai_integration.harnesses.codex.runner import codex_exec_environment
from ai_integration.harnesses.process import end_process_group

# The account's models as its codex last listed them, raw, in the account folder
CODEX_MODEL_OPTIONS_FILENAME: Final = "minds_codex_model_options.json"
CODEX_MODEL_PROBE_TIMEOUT_SECONDS: Final = 30.0
# How long a folder whose probe failed or listed nothing goes unprobed in this process
CODEX_MODEL_PROBE_RETRY_SECONDS: Final = 300.0
# OpenAI's smallest model families across versions, e.g. gpt-5.6-luna and gpt-5-mini
_SMALL_MODEL_FAMILIES: Final = frozenset({"luna", "mini"})
_MODELS_KEY: Final = "models"
_VERSION_PATTERN: Final = re.compile(r"\d+(\.\d+)*")
_CLIENT_INFO: Final[Mapping[str, str]] = {"name": "ai-integration", "version": "1"}
_INITIALIZE_REQUEST_ID: Final = 1
_MODEL_LIST_REQUEST_ID: Final = 2
_READ_CHUNK_BYTES: Final = 65536
_STDERR_DETAIL_CHARS: Final = 500
_failed_probe_lock: Final = threading.Lock()
_failed_probe_at_by_account_dir: Final[dict[Path, float]] = {}


class CodexModelProbeError(Exception):
    """A codex bound to the account folder could not be asked for its models."""


class _ReasoningEffortOption(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    reasoning_effort: str = Field(alias="reasoningEffort")


class CodexAccountModel(BaseModel):
    """One model of an account's ``model/list``, as far as choosing a model and its effort reads it."""

    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)

    model: str = Field(description="The model's id, as codex exec --model takes it")
    is_default: bool = Field(
        default=False,
        alias="isDefault",
        description="Whether a run naming no model runs on it",
    )
    supported_reasoning_efforts: tuple[_ReasoningEffortOption, ...] = Field(
        default=(),
        alias="supportedReasoningEfforts",
        description="The reasoning efforts it takes",
    )


def codex_model_options_path(codex_home: Path) -> Path:
    """Where the models of the codex whose home is ``codex_home`` are kept."""
    return codex_home / CODEX_MODEL_OPTIONS_FILENAME


def read_codex_model_entries(path: Path) -> tuple[dict[str, object], ...]:
    """The raw ``model/list`` entries kept at ``path``; none when it is missing or unreadable."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    entries = kept.get(_MODELS_KEY) if isinstance(kept, dict) else None
    if not isinstance(entries, list):
        return ()
    return tuple(entry for entry in entries if isinstance(entry, dict))


def write_codex_model_entries(
    path: Path, entries: Sequence[Mapping[str, object]]
) -> None:
    """Keep the raw ``model/list`` ``entries`` at ``path``, replacing what was there whole; raises ``OSError``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete_on_close=False,
    ) as temporary:
        json.dump({_MODELS_KEY: [dict(entry) for entry in entries]}, temporary)
        temporary.close()
        Path(temporary.name).replace(path)


def parse_codex_account_models(
    entries: Sequence[Mapping[str, object]],
) -> tuple[CodexAccountModel, ...]:
    """The models of ``entries``, skipping any that is not a model."""
    models: list[CodexAccountModel] = []
    for entry in entries:
        with contextlib.suppress(ValidationError):
            models.append(CodexAccountModel.model_validate(entry))
    return tuple(models)


def _send(process: subprocess.Popen[str], message: Mapping[str, object]) -> None:
    if process.stdin is None:
        raise CodexModelProbeError("codex app-server has no stdin")
    try:
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        process.stdin.flush()
    except OSError as e:
        raise CodexModelProbeError(f"codex app-server stopped reading: {e}") from e


def _decoded_line(line: bytes) -> dict[str, object] | None:
    try:
        decoded = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def _await_reply(
    stdout_fd: int, pending: bytearray, request_id: int, deadline: float
) -> dict[str, object]:
    """The reply to ``request_id``, read past whatever codex printed ahead of it."""
    with selectors.DefaultSelector() as selector:
        selector.register(stdout_fd, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            line_end = pending.find(b"\n")
            if line_end >= 0:
                reply = _decoded_line(bytes(pending[:line_end]))
                del pending[: line_end + 1]
                if reply is not None and reply.get("id") == request_id:
                    return reply
                continue
            if selector.select(max(deadline - time.monotonic(), 0.0)):
                pending.extend(_read_chunk(stdout_fd))
    raise CodexModelProbeError("codex app-server did not answer in time")


def _read_chunk(stdout_fd: int) -> bytes:
    try:
        chunk = os.read(stdout_fd, _READ_CHUNK_BYTES)
    except OSError as e:
        raise CodexModelProbeError(f"could not read codex app-server: {e}") from e
    if not chunk:
        raise CodexModelProbeError("codex app-server exited without answering")
    return chunk


def _model_list_data(reply: Mapping[str, object]) -> tuple[dict[str, object], ...]:
    result = reply.get("result")
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list):
        raise CodexModelProbeError(
            f"codex app-server listed no models: {reply.get('error') or reply}"
        )
    return tuple(entry for entry in data if isinstance(entry, dict))


def _ask_for_models(
    process: subprocess.Popen[str], deadline: float
) -> tuple[dict[str, object], ...]:
    if process.stdout is None:
        raise CodexModelProbeError("codex app-server has no stdout")
    stdout_fd = process.stdout.fileno()
    pending = bytearray()
    _send(
        process,
        {
            "id": _INITIALIZE_REQUEST_ID,
            "method": "initialize",
            "params": {
                "clientInfo": dict(_CLIENT_INFO),
                "capabilities": {"experimentalApi": True},
            },
        },
    )
    _await_reply(stdout_fd, pending, _INITIALIZE_REQUEST_ID, deadline)
    _send(process, {"method": "initialized", "params": {}})
    _send(
        process,
        {
            "id": _MODEL_LIST_REQUEST_ID,
            "method": "model/list",
            "params": {"includeHidden": False},
        },
    )
    return _model_list_data(
        _await_reply(stdout_fd, pending, _MODEL_LIST_REQUEST_ID, deadline)
    )


def probe_codex_model_entries(
    account_dir: Path, *, timeout_seconds: float = CODEX_MODEL_PROBE_TIMEOUT_SECONDS
) -> tuple[dict[str, object], ...]:
    """The raw ``model/list`` entries a ``codex app-server`` bound to ``account_dir`` answers; raises ``CodexModelProbeError``."""
    deadline = time.monotonic() + timeout_seconds
    with (
        tempfile.TemporaryDirectory(prefix="codex_models_") as scratch,
        tempfile.TemporaryFile() as stderr_file,
    ):
        try:
            process = subprocess.Popen(
                ["codex", "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                encoding="utf-8",
                errors="replace",
                env=codex_exec_environment(account_dir, os.environ),
                cwd=scratch,
                start_new_session=True,
            )
        except OSError as e:
            raise CodexModelProbeError(f"could not start codex: {e}") from e
        failure: CodexModelProbeError | None = None
        with process:
            try:
                return _ask_for_models(process, deadline)
            except CodexModelProbeError as e:
                failure = e
            finally:
                end_process_group(process)
        stderr_file.seek(0)
        stderr_tail = (
            stderr_file.read()
            .decode("utf-8", errors="replace")
            .strip()[-_STDERR_DETAIL_CHARS:]
        )
        raise CodexModelProbeError(
            f"{failure}: {stderr_tail}" if stderr_tail else str(failure)
        ) from failure


def _is_probe_resting(account_dir: Path) -> bool:
    with _failed_probe_lock:
        failed_at = _failed_probe_at_by_account_dir.get(account_dir)
    return (
        failed_at is not None
        and time.monotonic() - failed_at < CODEX_MODEL_PROBE_RETRY_SECONDS
    )


def _note_probe_outcome(account_dir: Path, *, is_answered: bool) -> None:
    with _failed_probe_lock:
        if is_answered:
            _failed_probe_at_by_account_dir.pop(account_dir, None)
        else:
            _failed_probe_at_by_account_dir[account_dir] = time.monotonic()


def read_codex_account_models(
    account_dir: Path, *, timeout_seconds: float = CODEX_MODEL_PROBE_TIMEOUT_SECONDS
) -> tuple[CodexAccountModel, ...]:
    """The account's models as last kept, else as its codex lists them now (kept for next time); none when neither answers.

    A folder whose probe failed or listed nothing is not probed again for ``CODEX_MODEL_PROBE_RETRY_SECONDS``.
    """
    path = codex_model_options_path(account_dir)
    entries = read_codex_model_entries(path)
    if entries or _is_probe_resting(account_dir):
        return parse_codex_account_models(entries)
    try:
        entries = probe_codex_model_entries(
            account_dir, timeout_seconds=timeout_seconds
        )
    except CodexModelProbeError:
        entries = ()
    _note_probe_outcome(account_dir, is_answered=bool(entries))
    if entries:
        with contextlib.suppress(OSError):
            write_codex_model_entries(path, entries)
    return parse_codex_account_models(entries)


def _version_of(model_id: str) -> tuple[int, ...]:
    """The dotted version in a model id ("gpt-5.6-luna" -> (5, 6)); () when it has none."""
    for part in model_id.split("-"):
        if _VERSION_PATTERN.fullmatch(part):
            return tuple(int(number) for number in part.split("."))
    return ()


def newest_codex_model_in(
    models: Sequence[CodexAccountModel], families: frozenset[str]
) -> CodexAccountModel | None:
    """The newest model of ``models`` whose id names one of ``families`` ("terra" for "gpt-6.1-terra"); None when there is none."""
    in_families = [
        model
        for model in models
        if families.intersection(model.model.lower().split("-"))
    ]
    if not in_families:
        return None
    return max(in_families, key=lambda model: _version_of(model.model))


def choose_small_codex_model(
    models: Sequence[CodexAccountModel],
) -> CodexAccountModel | None:
    """The newest model of ``models`` in one of OpenAI's smallest families; None when there is none."""
    return newest_codex_model_in(models, _SMALL_MODEL_FAMILIES)


def _effort_of(value: str) -> AIEffort | None:
    if value == NO_EFFORT_VALUE:
        return AIEffort.OFF
    return next((effort for effort in AIEffort if effort.value == value), None)


def codex_model_effort_levels(
    models: Sequence[CodexAccountModel], model: str | None
) -> tuple[AIEffort, ...]:
    """The levels ``model`` takes, None meaning the account's default model, as ``models`` lists them; none when it lists no such model."""
    listed = next(
        (
            each
            for each in models
            if (each.model == model if model is not None else each.is_default)
        ),
        None,
    )
    if listed is None:
        return ()
    taken = {
        _effort_of(option.reasoning_effort)
        for option in listed.supported_reasoning_efforts
    }
    return tuple(effort for effort in AIEffort if effort in taken)
