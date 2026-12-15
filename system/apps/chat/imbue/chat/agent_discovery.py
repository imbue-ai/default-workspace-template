"""Discover mngr-managed agents using the mngr Python API."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from collections.abc import Sequence
from datetime import datetime
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.chat.harnesses.harness_type import DEFAULT_HARNESS
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.harness_type import parse_harness
from imbue.concurrency_group.concurrency_group import ConcurrencyGroup
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.mngr.api.find import AgentMatch
from imbue.mngr.api.find import ensure_agent_started
from imbue.mngr.api.find import find_all_agents
from imbue.mngr.api.find import find_one_agent
from imbue.mngr.api.find import resolve_to_started_host_and_agent
from imbue.mngr.api.find import resolve_to_started_host_and_running_agent
from imbue.mngr.api.find import start_agent_for_delivery
from imbue.mngr.api.list import ErrorBehavior
from imbue.mngr.api.list import list_agents
from imbue.mngr.api.message import MessageResult
from imbue.mngr.api.message import send_key_chord_to_agents
from imbue.mngr.api.message import send_message_to_agents
from imbue.mngr.api.providers import close_provider_instances_for_context
from imbue.mngr.config.consts import ROOT_CONFIG_FILENAME
from imbue.mngr.config.data_types import MngrContext
from imbue.mngr.config.host_dir import read_default_host_dir
from imbue.mngr.config.host_dir import read_root_name
from imbue.mngr.config.loader import load_config
from imbue.mngr.config.pre_readers import derive_project_config_dir
from imbue.mngr.config.pre_readers import get_local_config_path
from imbue.mngr.config.pre_readers import get_project_config_path
from imbue.mngr.config.pre_readers import get_user_config_path
from imbue.mngr.errors import AgentNoLongerIdleError
from imbue.mngr.errors import AgentNotFoundError
from imbue.mngr.errors import MessageLockTimeoutError
from imbue.mngr.errors import MngrError
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.interfaces.agent import AgentInterface
from imbue.mngr.interfaces.agent import HasCompactionMixin
from imbue.mngr.interfaces.agent import require_compaction_agent
from imbue.mngr.interfaces.host import OnlineHostInterface
from imbue.mngr.main import get_or_create_plugin_manager
from imbue.mngr.primitives import AgentAddress
from imbue.mngr.primitives import AgentId
from imbue.mngr.primitives import AgentName
from imbue.mngr.utils.env_utils import parse_env_file
from imbue.mngr_autocompact.config import AutoCompactPluginConfig
from imbue.mngr_autocompact.config import ContextCompactionMode
from imbue.mngr_autocompact.manager import COMPACTION_MESSAGE_LOCK_TIMEOUT_SECONDS

logger = _loguru_logger


def get_host_dir() -> Path:
    """Return the mngr host directory from the environment.

    Falls back to ``~/.mngr`` when ``MNGR_HOST_DIR`` is unset. This is the
    canonical resolver shared by both the API layer (``server._find_active_agent``)
    and the activity-state tracker (``AgentManager``).
    """
    return Path(os.environ.get("MNGR_HOST_DIR", str(Path.home() / ".mngr")))


def agent_tmux_session_name(agent_name: str) -> str:
    """The tmux session an agent runs in: mngr's ``prefix`` (``MNGR_PREFIX``, ``mngr-`` unset) and its name."""
    return f"{os.environ.get('MNGR_PREFIX', 'mngr-')}{agent_name}"


class AgentInfo(FrozenModel):
    """Lightweight agent info for the web UI."""

    id: str = Field(description="The agent's unique identifier")
    name: str = Field(description="The agent's human-readable name")
    state: str = Field(description="The agent's lifecycle state (e.g. RUNNING, STOPPED)")
    agent_state_dir: Path = Field(description="Path to the agent's state directory on the local host")
    claude_config_dir: Path = Field(description="Path to the Claude config directory for this agent")
    labels: dict[str, str] = Field(default_factory=dict, description="Agent labels")
    work_dir: str | None = Field(default=None, description="Agent working directory path")
    harness: HarnessType = Field(
        default=DEFAULT_HARNESS,
        description="The agent's harness, narrowed from mngr's AgentDetails.type. Resolved here and nowhere else.",
    )
    create_time: datetime | None = Field(default=None, description="When the agent was created, if known")


def _load_live_mngr_config(cg: ConcurrencyGroup) -> MngrContext:
    # strict=False: a settings file written for a newer mngr than the one this
    # process imported must degrade to a logged warning, not a parse error. This
    # server re-reads `.mngr/settings.toml` through long-lived in-memory code, so
    # during an update the file can briefly be newer than the code -- and a strict
    # parse would turn every agent listing and message send into a 500, taking
    # down the very chat channel needed to finish the update. `mngr config set`
    # and the CLI keep strict parsing; only this live read degrades.
    return load_config(get_or_create_plugin_manager(), cg, is_interactive=False, strict=False)


def _get_mngr_context() -> tuple[MngrContext, ConcurrencyGroup]:
    cg = ConcurrencyGroup(name="chat-app")
    cg.__enter__()
    try:
        mngr_ctx = _load_live_mngr_config(cg)
    except BaseException:
        cg.__exit__(None, None, None)
        raise
    return mngr_ctx, cg


class _SettingsFileStamp(FrozenModel):
    """The stat fields of a settings file that change when it is written or replaced."""

    inode: int = Field(description="st_ino")
    size: int = Field(description="st_size")
    mtime_ns: int = Field(description="st_mtime_ns")
    ctime_ns: int = Field(description="st_ctime_ns")


class _ConfigSources(FrozenModel):
    """What a loaded mngr config was read from."""

    environment: dict[str, str] = Field(description="The process environment")
    cwd: Path = Field(description="The working directory; its git root is the project")
    settings_files: dict[Path, _SettingsFileStamp | None] = Field(
        description="Each settings file mngr reads, with its stamp (None for a missing file)"
    )


def _stat_stamp(path: Path) -> _SettingsFileStamp | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return _SettingsFileStamp(
        inode=stat.st_ino, size=stat.st_size, mtime_ns=stat.st_mtime_ns, ctime_ns=stat.st_ctime_ns
    )


def _read_config_sources(mngr_ctx: MngrContext) -> _ConfigSources:
    """The sources ``load_config`` read ``mngr_ctx``'s config from, as they are now."""
    paths = [read_default_host_dir() / ROOT_CONFIG_FILENAME, get_user_config_path(mngr_ctx.profile_dir)]
    project_config_dir = derive_project_config_dir(read_root_name(), mngr_ctx.project_root)
    if project_config_dir is not None:
        paths.extend((get_project_config_path(project_config_dir), get_local_config_path(project_config_dir)))
    return _ConfigSources(
        environment=dict(os.environ),
        cwd=Path.cwd(),
        settings_files={path: _stat_stamp(path) for path in paths},
    )


class SweepMngrConfig(MutableModel):
    """The workspace's mngr config for the idle sweep, loaded again only when one of its sources has changed.

    Loading it is most of a sweep tick's CPU. Every tick compares every source, so an edit (the kill switch
    included) takes effect at the next tick.
    """

    model_config = {"extra": "forbid", "frozen": False}

    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _loaded: MngrContext | None = PrivateAttr(default=None)
    _loaded_from: _ConfigSources | None = PrivateAttr(default=None)

    def context_on(self, cg: ConcurrencyGroup) -> MngrContext:
        """A context on ``cg`` holding the config ``load_config`` would read now."""
        with self._lock:
            loaded = self._loaded
            sources_now = None if loaded is None else _read_config_sources(loaded)
            if loaded is not None and sources_now == self._loaded_from:
                return loaded.model_copy_update(to_update(loaded.field_ref().concurrency_group, cg))
            mngr_ctx = _load_live_mngr_config(cg)
            sources_after = _read_config_sources(mngr_ctx)
            if loaded is not None:
                # Its watchdog thread would otherwise outlive it.
                loaded.suspension_watchdog.shutdown()
            self._loaded = mngr_ctx
            # A load whose sources changed while it ran may have read a file mid-edit, so it is not reused.
            self._loaded_from = sources_after if sources_after == sources_now else None
            return mngr_ctx


CompactByNameFn = Callable[[MngrContext, Sequence[AgentName]], Sequence[AgentName]]


def compact_stale_agents_if_enabled(
    names: Sequence[str], compact_by_name: CompactByNameFn, sweep_config: SweepMngrConfig
) -> list[str]:
    """Compact whichever of the named agents are stale, when the workspace's mngr config has proactive compaction on.

    Returns the names compacted. mngr caches provider instances per context, so the call closes its
    context's instances when it ends.
    """
    cg = ConcurrencyGroup(name="chat-app")
    cg.__enter__()
    try:
        mngr_ctx = sweep_config.context_on(cg)
        try:
            config = mngr_ctx.get_plugin_config("autocompact", AutoCompactPluginConfig)
            if config.mode != ContextCompactionMode.PROACTIVE_TIMER:
                return []
            compacted = compact_by_name(mngr_ctx, [AgentName(name) for name in names])
        finally:
            close_provider_instances_for_context(mngr_ctx)
    finally:
        cg.__exit__(None, None, None)
    return [str(name) for name in compacted]


def _read_claude_config_dir_from_env(env_file: Path) -> Path | None:
    """Parse `env_file` and return CLAUDE_CONFIG_DIR if present, else None."""
    if not env_file.exists():
        return None
    try:
        env_vars = parse_env_file(env_file.read_text())
    except OSError:
        logger.debug("Failed to read env file: {}", env_file)
        return None
    value = env_vars.get("CLAUDE_CONFIG_DIR")
    if not value:
        return None
    return Path(value)


@pure
def agent_state_dir(host_dir: Path, agent_id: str) -> Path:
    """Where mngr keeps one agent's state under a host dir: ``<host_dir>/agents/<agent_id>``."""
    return host_dir / "agents" / agent_id


def read_claude_config_dir_from_env_file(state_dir: Path) -> Path:
    """Resolve a Claude agent's effective Claude config dir.

    In the current layout no agent or host env file sets CLAUDE_CONFIG_DIR
    at all -- every claude in the workspace resolves claude's own default,
    the shared `~/.claude` -- so the normal outcome is step 4. Steps 1-3
    mirror the env-resolution chain the agent's own tmux session uses at
    startup (mngr sources the host env, then the agent env), so an agent
    that somehow carries an explicit pin (e.g. one created from a shell
    with the var exported) is still watched at the dir it actually uses:

    1. Agent's per-agent env file (`<state_dir>/env`).
    2. Host env file (`$MNGR_HOST_DIR/env`).
    3. Conventional per-agent path (`<state_dir>/plugin/claude/
       anthropic`) if it exists on disk (an isolated mngr_claude agent).
    4. The shared `~/.claude` (claude's default when the var is unset).
    """
    # 1. Per-agent env (an explicitly pinned agent)
    per_agent = _read_claude_config_dir_from_env(state_dir / "env")
    if per_agent is not None:
        return per_agent
    # 2. Host env (nothing writes this anymore; kept as an env-chain mirror)
    host_dir = os.environ.get("MNGR_HOST_DIR", "")
    if host_dir:
        host_level = _read_claude_config_dir_from_env(Path(host_dir) / "env")
        if host_level is not None:
            return host_level
    # 3. Conventional per-agent path (an isolated mngr_claude agent)
    conventional = state_dir / "plugin" / "claude" / "anthropic"
    if conventional.exists():
        return conventional
    # 4. Claude's own default: the shared ~/.claude
    return Path.home() / ".claude"


def discover_agents(
    provider_names: tuple[str, ...] | None = None,
    include_filters: tuple[str, ...] = (),
    exclude_filters: tuple[str, ...] = (),
) -> list[AgentInfo]:
    """List all mngr-managed agents."""
    mngr_ctx, cg = _get_mngr_context()
    try:
        result = list_agents(
            mngr_ctx=mngr_ctx,
            is_streaming=False,
            include_filters=include_filters,
            exclude_filters=exclude_filters,
            provider_names=provider_names,
            error_behavior=ErrorBehavior.CONTINUE,
        )
    finally:
        cg.__exit__(None, None, None)

    # Use default host dir from mngr config for local agents
    default_host_dir = mngr_ctx.config.default_host_dir

    agents: list[AgentInfo] = []
    for agent_details in result.agents:
        agent_id = str(agent_details.id)
        agent_name = str(agent_details.name)
        state = str(agent_details.state.value) if agent_details.state else "unknown"

        # Compute agent state dir from the default host dir
        state_dir = agent_state_dir(default_host_dir, agent_id)

        # Get CLAUDE_CONFIG_DIR from the agent's env file
        claude_config_dir = read_claude_config_dir_from_env_file(state_dir)

        agents.append(
            AgentInfo(
                id=agent_id,
                name=agent_name,
                state=state,
                agent_state_dir=state_dir,
                claude_config_dir=claude_config_dir,
                labels=dict(agent_details.labels),
                work_dir=str(agent_details.work_dir),
                harness=parse_harness(str(agent_details.type)),
                create_time=agent_details.create_time,
            )
        )

    return agents


DiscoverFn = Callable[[AgentId, MngrContext], Sequence[AgentMatch]]
SendFn = Callable[[Sequence[AgentMatch], str, MngrContext], MessageResult]
# Press a tmux key token (e.g. "M-q") into a resolved set of agents' panes. Same shape as
# SendFn -- the str is the key token rather than message text.
PressFn = Callable[[Sequence[AgentMatch], str, MngrContext], MessageResult]
# Ask mngr to compact the agent with this id now, with these compaction instructions (if any).
CompactFn = Callable[[AgentId, str | None, MngrContext], None]

# How long a send waits before each new try at an agent not accepting messages yet, or a host too loaded to answer.
_WAIT_OUT_DELAYS_SECONDS: Final[tuple[float, ...]] = (1.0, 2.0, 4.0)


def _is_never_taken_back() -> bool:
    """For a send no stop can take back."""
    return False


def _discover_locations(agent_id: AgentId, mngr_ctx: MngrContext) -> Sequence[AgentMatch]:
    """Resolve an agent id to its location via a full mngr discovery.

    Raises ``AgentNotFoundError`` when the id matches no agent -- ``find_all_agents``
    does not return empty for an unmatched identifier.
    """
    return find_all_agents(
        addresses=(AgentAddress(agent=agent_id),),
        filter_all=False,
        target_state=None,
        mngr_ctx=mngr_ctx,
    )


def _send_to(matches: Sequence[AgentMatch], message: str, mngr_ctx: MngrContext) -> MessageResult:
    """Send a message to a pre-resolved set of agents, auto-starting STOPPED ones."""
    return send_message_to_agents(
        mngr_ctx=mngr_ctx,
        message_content=message,
        agents_to_message=matches,
        error_behavior=ErrorBehavior.CONTINUE,
        is_start_desired=True,
    )


class SendFailedError(Exception):
    """A send was attempted and refused, carrying the reason in the harness's own words.

    Raised on the chat path only, where the reason has somewhere to go: the endpoint turns it
    into the failure the composer shows. The other callers of ``send_message_to_agent`` check
    the returned reason instead, so this changes nothing for them.

    ``kind`` is mngr's classification of the failure, or the chat app's own for a failure it met itself, which is
    what lets the chat decide what to offer: trying again can clear a blocked input, where only a restart is left for
    a pane that is gone. Unknown when mngr did not classify it. ``is_delivered`` marks a send the agent took before a
    dialog blocked it, which carries the same kind as one refused before anything was typed but must never be sent
    again.
    """

    def __init__(self, detail: str, kind: str = "unknown", is_delivered: bool = False) -> None:
        self.detail = detail
        self.kind = kind
        self.is_delivered = is_delivered
        super().__init__(detail)


class SendDelivery(UpperCaseStrEnum):
    """How a send that reached its agent got there."""

    # mngr confirmed it, or settled it from the agent's screen.
    DELIVERED = auto()
    # mngr could not confirm the first send, so it was sent once more, and that one landed. The
    # first may have landed too, so the agent may hold the message twice.
    RESENT = auto()


# The kind of a send whose agent had to be started first and would not start. The chat app's own, apart from mngr's
# ``agent_unreachable`` (a pane that is gone): starting it again is worth trying, so the page offers Try again.
AGENT_START_FAILED_SEND_FAILURE_KIND: Final[str] = "agent_start_failed"


class AgentStartFailedError(SendFailedError):
    """A send that had to start its agent first, and the start itself failed: nothing is starting, so waiting will not
    help."""

    def __init__(self, agent_name: str, error: Exception) -> None:
        super().__init__(
            f"Could not start agent '{agent_name}' for a send: {error}", AGENT_START_FAILED_SEND_FAILURE_KIND
        )


# The reason a send that reached no agent carries when mngr gave none.
NO_REASON_SEND_FAILURE: Final[str] = "The send reached no agent, and mngr gave no reason."


class SendFailure(FrozenModel):
    """Why a send did not land: the harness's own words, plus mngr's classification of them."""

    reason: str
    kind: str
    is_delivered: bool = Field(
        default=False, description="Whether the agent took the message before a dialog blocked it"
    )


def delivered_or_raise(result: SendDelivery | SendFailure) -> SendDelivery:
    """Turn a send's reason into an exception, or report how it was delivered.

    The chat path raises rather than returning the reason: the session's send already treats an
    exception as an expected exit (it resolves its in-flight record in a ``finally`` and lets the
    request fail with the draft kept), and the endpoint turns it into the failure the composer shows.
    """
    if isinstance(result, SendFailure):
        raise SendFailedError(result.reason, result.kind, result.is_delivered)
    return result


def _first_failure(result: MessageResult) -> SendFailure:
    """Why a send that reached no agent failed, in the harness's own words.

    Each of ``result.failures`` carries the reason alone and mngr's classification of it, so
    nothing here parses prose or strips framing -- the notice supplies its own title and sits in
    the failing agent's own chat.
    """
    for failure in result.failures:
        if failure.reason:
            return SendFailure(reason=failure.reason, kind=str(failure.kind))
    # A send can also land and THEN be blocked: the text was accepted and a dialog appeared
    # behind it that mngr could not clear. mngr keeps that apart from a failure -- the message
    # is not lost -- so it is in blocked_agents, and reading only failures above dropped it into
    # the catch-all below. That told the user their agent was unreachable when it was sitting
    # on a dialog, and, because the buttons follow the kind, offered a restart instead of the
    # Retry that answering the dialog makes work.
    for agent_name, blocked_message in result.blocked_agents:
        if blocked_message:
            return SendFailure(
                reason=_without_send_prefix(blocked_message, agent_name),
                kind=str(SendFailureKind.INPUT_BLOCKED),
                is_delivered=True,
            )
    # mngr reported no reason, so nothing says the agent is gone: unclassified, as mngr's own default is.
    return SendFailure(reason=NO_REASON_SEND_FAILURE, kind=str(SendFailureKind.UNKNOWN))


def _without_send_prefix(message: str, agent_name: str) -> str:
    """Drop mngr's standalone-raise framing from a blocked message before showing it.

    ``blocked_agents`` carries ``str(exception)``, not the bare reason ``failures`` carries, so
    it still has the "Failed to send message to agent X: " a raised error needs and a notice
    titled for that agent does not.
    """
    prefix = f"Failed to send message to agent {agent_name}: "
    return message[len(prefix) :] if message.startswith(prefix) else message


@pure
def _is_location_miss(result: MessageResult) -> bool:
    """Whether a send reached no agent only because the agent was not where it was looked for.

    Only then was nothing typed, so only then may the message be sent again at a freshly
    discovered location. Any other failure is the answer: an unconfirmed submission's text may
    already be in the agent's input, and a blocked send was delivered, so sending either again
    can deliver the message twice. A send that recorded nothing at all reached no agent either.
    """
    return not result.blocked_agents and all(
        failure.kind == SendFailureKind.AGENT_NOT_FOUND for failure in result.failures
    )


@pure
def _is_every_failure_of_kind(result: MessageResult, *kinds: SendFailureKind) -> bool:
    """Whether the send failed for every agent it reached, each time for one of ``kinds``, and blocked none."""
    return (
        not result.blocked_agents
        and len(result.failures) > 0
        and all(failure.kind in kinds for failure in result.failures)
    )


@pure
def _is_untaken(result: MessageResult) -> bool:
    """Whether every agent the send reached left the message untaken, and cleared it from its input box.

    Nothing was delivered and nothing is left to append to, so the message may be sent again at once.
    """
    return _is_every_failure_of_kind(result, SendFailureKind.NOT_SUBMITTED)


@pure
def _is_unstarted(result: MessageResult) -> bool:
    """Whether every agent the send reached was down and would not start.

    Nothing was typed, and a start can fail for a passing reason, so the message may be sent again at once.
    """
    return _is_every_failure_of_kind(result, SendFailureKind.AGENT_UNREACHABLE)


@pure
def _is_unsure(result: MessageResult) -> bool:
    """Whether nothing shows if the send reached its agents: mngr could not confirm it, or failed in a way it
    could not classify, after which the text may have been typed.

    The message may have arrived or not. Not sending one that never arrived is worse than sending
    one twice, so such a send is sent once more.
    """
    return _is_every_failure_of_kind(result, SendFailureKind.SUBMISSION_UNCONFIRMED, SendFailureKind.UNKNOWN)


@pure
def _is_worth_waiting_out(result: MessageResult) -> bool:
    """Whether the send failed only because the agent is not accepting messages yet, or its host is too loaded to
    say: nothing was typed, and trying again shortly can help."""
    return _is_every_failure_of_kind(result, SendFailureKind.NOT_READY, SendFailureKind.STATE_UNKNOWN)


class _SendAttempt(FrozenModel):
    """What one send through ``MngrMessenger`` came to, its repeats included."""

    result: MessageResult
    is_resent: bool


def _delivery_of(attempt: _SendAttempt) -> SendDelivery:
    """How a send that reached its agent got there."""
    return SendDelivery.RESENT if attempt.is_resent else SendDelivery.DELIVERED


def _press_to(matches: Sequence[AgentMatch], key: str, mngr_ctx: MngrContext) -> MessageResult:
    """Press ``key`` into a pre-resolved set of agents' panes (never auto-starting).

    Unlike a text send, a key chord targets a live turn (there is nothing to flush in a
    stopped agent), so ``is_start_desired`` stays False -- a stopped agent just fails the
    press and the caller reports it, rather than being resurrected to receive a keystroke.
    """
    return send_key_chord_to_agents(
        mngr_ctx=mngr_ctx,
        key=key,
        agents_to_message=matches,
        error_behavior=ErrorBehavior.CONTINUE,
        is_start_desired=False,
    )


# The kind a /compact the chat cannot ask mngr for right now is declined with: the agent is mid-turn,
# which a compaction would abort, or it is not running.
COMPACT_UNAVAILABLE_SEND_FAILURE_KIND: Final[str] = "compact_unavailable"
COMPACT_WHILE_BUSY_DETAIL: Final[str] = "The agent is busy. Send /compact again once it has finished."


def request_idle_compaction(agent: HasCompactionMixin, instructions: str | None) -> None:
    """Request a compaction of ``agent`` as the idle sweep does, only while mngr sees it idle.

    mngr re-checks the idle period once it holds the agent's message lock, so a turn that started
    meanwhile is not aborted by the compaction. Raises ``SendFailedError`` with
    ``COMPACT_UNAVAILABLE_SEND_FAILURE_KIND`` when the agent is not idle.
    """
    idle_since = agent.get_idle_since()
    if idle_since is None:
        raise SendFailedError(COMPACT_WHILE_BUSY_DETAIL, COMPACT_UNAVAILABLE_SEND_FAILURE_KIND)
    try:
        agent.request_compaction(
            instructions=instructions,
            message_lock_timeout_seconds=COMPACTION_MESSAGE_LOCK_TIMEOUT_SECONDS,
            expected_idle_since=idle_since,
        )
    except (MessageLockTimeoutError, AgentNoLongerIdleError) as e:
        raise SendFailedError(COMPACT_WHILE_BUSY_DETAIL, COMPACT_UNAVAILABLE_SEND_FAILURE_KIND) from e


def _compact(agent_id: AgentId, instructions: str | None, mngr_ctx: MngrContext) -> None:
    """Have mngr compact the running agent with ``agent_id`` now, if it sees it idle (``request_idle_compaction``)."""
    host_ref, agent_ref = find_one_agent(AgentAddress(agent=agent_id), mngr_ctx)
    agent, _host = resolve_to_started_host_and_running_agent(
        host_ref=host_ref, agent_ref=agent_ref, allow_auto_start=False, mngr_ctx=mngr_ctx
    )
    request_idle_compaction(require_compaction_agent(agent), instructions)


class MngrMessenger(FrozenModel):
    """Sends a message to (or presses a key chord into) an agent, preferring a known location.

    Holds the side-effecting mngr collaborators (`discover`, `send`, `press`) as injected
    fields so tests can substitute deterministic fakes without monkeypatching. `AgentManager`
    owns one instance with the real defaults.
    """

    discover: DiscoverFn = _discover_locations
    send: SendFn = _send_to
    press: PressFn = _press_to
    compact: CompactFn = _compact
    pause: Callable[[float], None] = time.sleep

    def send_to_agent(
        self,
        agent_id: AgentId,
        message: str,
        known_locations: Sequence[AgentMatch],
        is_resent_when_unsure: bool = True,
        is_taken_back: Callable[[], bool] = _is_never_taken_back,
    ) -> SendDelivery | SendFailure:
        """Send to the agent with ``agent_id`` at ``known_locations``, else discovery.

        Returns how the message was delivered, or the reason it was not. The reason is the
        harness's own words -- "the agent is in shell mode with an unsubmitted command", say --
        and it exists to be shown to the user, who can usually act on it. Reducing it to a bool
        here would leave the UI with nothing to report but the fact of failure.

        ``known_locations`` (the caller's already-resolved location, from the live
        observe cache) is messaged directly -- no discovery. With no known location, or
        when that send finds the agent is not there (the location went stale: destroyed,
        recreated, or moved hosts), it falls back to a full mngr discovery. Any other
        failure at the known location is returned as is (see ``_is_location_miss``), with these
        exceptions, each repeated wherever it was sent. An agent not accepting messages yet, or a
        host too loaded to say, is tried again with a short backoff (``_is_worth_waiting_out``). A
        message the agent never took and cleared from its input box, or one for an agent that was
        down and would not start, is sent once more (``_is_untaken``, ``_is_unstarted``). And unless
        ``is_resent_when_unsure`` is off, one nothing shows reached the agent is sent once more
        (``_is_unsure``), which is ``SendDelivery.RESENT`` when that second send lands; its failure
        is returned, so such a message is never sent a third time. None of these sends goes out once
        ``is_taken_back`` says a stop has handed the message back to the user, nor does the send at a
        discovered location: the failure so far is returned. The id is globally unique, so discovery
        resolves to exactly the intended agent, never fanning out across same-named agents on other
        hosts. STOPPED agents are auto-started (`is_start_desired=True`).
        """
        mngr_ctx, cg = _get_mngr_context()
        try:
            if known_locations:
                attempt = self._send_with_repeats(
                    known_locations, message, mngr_ctx, is_resent_when_unsure, is_taken_back
                )
                if attempt.result.successful_agents:
                    return _delivery_of(attempt)
                if attempt.is_resent or not _is_location_miss(attempt.result) or is_taken_back():
                    return _first_failure(attempt.result)
            matches = self.discover(agent_id, mngr_ctx)
            attempt = self._send_with_repeats(matches, message, mngr_ctx, is_resent_when_unsure, is_taken_back)
            if attempt.result.successful_agents:
                return _delivery_of(attempt)
            return _first_failure(attempt.result)
        finally:
            cg.__exit__(None, None, None)

    def _send_with_repeats(
        self,
        matches: Sequence[AgentMatch],
        message: str,
        mngr_ctx: MngrContext,
        is_resent_when_unsure: bool,
        is_taken_back: Callable[[], bool],
    ) -> _SendAttempt:
        """Send to ``matches``, again while it is worth waiting (``_is_worth_waiting_out``), once more when the agent
        never took the message or would not start (``_is_untaken``, ``_is_unstarted``), and once more when nothing
        shows it arrived (``_is_unsure``, unless ``is_resent_when_unsure`` is off). No repeat goes out once
        ``is_taken_back`` says so."""
        result = self.send(matches, message, mngr_ctx)
        for delay_seconds in _WAIT_OUT_DELAYS_SECONDS:
            if not _is_worth_waiting_out(result):
                break
            self.pause(delay_seconds)
            if is_taken_back():
                return _SendAttempt(result=result, is_resent=False)
            result = self.send(matches, message, mngr_ctx)
        if (_is_untaken(result) or _is_unstarted(result)) and not is_taken_back():
            result = self.send(matches, message, mngr_ctx)
        if is_resent_when_unsure and _is_unsure(result) and not is_taken_back():
            return _SendAttempt(result=self.send(matches, message, mngr_ctx), is_resent=True)
        return _SendAttempt(result=result, is_resent=False)

    def press_key_chord_to_agent(self, agent_id: AgentId, key: str, known_locations: Sequence[AgentMatch]) -> bool:
        """Press ``key`` into the agent with ``agent_id`` at ``known_locations``, else discovery.

        The key-chord sibling of ``send_to_agent``: it tries the known location first, but
        falls back to discovery whenever the press there reached no agent, not only on a
        location miss. It delivers a keystroke rather than text and never auto-starts a
        stopped agent. Returns True when the chord reached the agent.
        """
        mngr_ctx, cg = _get_mngr_context()
        try:
            if known_locations and self.press(known_locations, key, mngr_ctx).successful_agents:
                return True
            matches = self.discover(agent_id, mngr_ctx)
            return bool(self.press(matches, key, mngr_ctx).successful_agents)
        finally:
            cg.__exit__(None, None, None)

    def press_key_reporting_failure(
        self, agent_id: AgentId, key: str, known_locations: Sequence[AgentMatch]
    ) -> SendFailure | None:
        """Press ``key`` into the agent with ``agent_id``, and say why when it was not pressed (None once it was).

        The agent is looked up again only when it was not at ``known_locations`` (``_is_location_miss``): a key
        the agent refused there is not pressed a second time. Never auto-starts a stopped agent.
        """
        mngr_ctx, cg = _get_mngr_context()
        try:
            if known_locations:
                result = self.press(known_locations, key, mngr_ctx)
                if result.successful_agents:
                    return None
                if not _is_location_miss(result):
                    return _first_failure(result)
            result = self.press(self.discover(agent_id, mngr_ctx), key, mngr_ctx)
            return None if result.successful_agents else _first_failure(result)
        finally:
            cg.__exit__(None, None, None)

    def request_compaction(self, agent_id: AgentId, instructions: str | None) -> None:
        """Have mngr compact the agent with ``agent_id`` now, through the same request the idle sweep makes.

        Raises ``SendFailedError``: with ``COMPACT_UNAVAILABLE_SEND_FAILURE_KIND`` when the agent is
        not idle, else with mngr's own words when the request fails. Raises mngr's
        ``AgentNotFoundError`` when mngr no longer lists the agent.
        """
        mngr_ctx, cg = _get_mngr_context()
        try:
            self.compact(agent_id, instructions, mngr_ctx)
        except AgentNotFoundError:
            raise
        except (MngrError, OSError) as e:
            raise SendFailedError(str(e)) from e
        finally:
            try:
                close_provider_instances_for_context(mngr_ctx)
            finally:
                cg.__exit__(None, None, None)


def _start_agent_by_name(agent_name: str, start: Callable[[AgentInterface, OnlineHostInterface], None]) -> None:
    """Find the named agent, bring its host up, and run ``start`` on it, in the mngr context every in-process call here loads."""
    mngr_ctx, cg = _get_mngr_context()
    try:
        host_ref, agent_ref = find_one_agent(AgentAddress(agent=AgentName(agent_name)), mngr_ctx)
        agent, host = resolve_to_started_host_and_agent(
            host_ref=host_ref,
            agent_ref=agent_ref,
            allow_auto_start=True,
            mngr_ctx=mngr_ctx,
        )
        start(agent, host)
    finally:
        cg.__exit__(None, None, None)


def start_agent(agent_name: str) -> None:
    """Ensure an agent is running, starting it if it is STOPPED, through mngr's own ``ensure_agent_started``.

    The start is additive: a no-op for an agent that is already running, and it leaves a DONE
    agent's lingering session as it is. A send relaunches a DONE agent instead, through
    ``start_agent_for_send``.

    Raises ``MngrError`` (e.g. ``AgentNotFoundError`` if the agent does
    not exist, or a start failure) -- callers surface these to the user.
    """
    _start_agent_by_name(agent_name, lambda agent, host: ensure_agent_started(agent, host, is_start_desired=True))


def start_agent_for_send(agent_name: str) -> None:
    """Bring an agent up so a message can be delivered to it, relaunching one whose process exited in its session (DONE).

    The same step ``mngr message`` takes before it delivers (``start_agent_for_delivery``). The chat
    takes it ahead of a send so it can wait for the agent to come up, and for codex's sends, which
    reach the agent over its daemon rather than through mngr's send, so sending a message revives a
    stopped or exited agent on every harness alike. Raises ``MngrError`` as ``start_agent`` does.
    """
    _start_agent_by_name(
        agent_name, lambda agent, host: start_agent_for_delivery(agent, host, agent.get_lifecycle_state())
    )
