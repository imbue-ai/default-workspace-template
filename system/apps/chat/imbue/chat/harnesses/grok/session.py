"""grok's session: a message sent during a turn is held for the outbox, stop and send-now end the turn through mngr
with one Ctrl+C, and the model bar shows a live model the agent's model list does not hold."""

from collections.abc import Callable
from typing import Final

from loguru import logger

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.agent_discovery import SendFailedError
from imbue.chat.harnesses.grok.model import agent_model_options
from imbue.chat.harnesses.grok.outbox import GrokOutbox
from imbue.chat.harnesses.grok.outbox import drop_outbox
from imbue.chat.harnesses.grok.outbox import get_outbox
from imbue.chat.harnesses.interrupt import IsCompactionInFlight
from imbue.chat.harnesses.interrupt import PressChord
from imbue.chat.harnesses.interrupt import RestartProcess
from imbue.chat.harnesses.interrupt import SettleActivity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import derived_option
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.session import FileHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.chat.harnesses.session import ShoulderTapOutcome
from imbue.chat.harnesses.session_watcher import AgentSessionWatcher
from imbue.chat.models import AgentInterruptError
from imbue.mngr.errors import SendFailureKind

# The tmux key that cancels grok's running turn.
GROK_CANCEL_KEY: Final[str] = "C-c"

_NOTHING_QUEUED: Final[str] = "nothing_queued"
_SEND_IN_FLIGHT: Final[str] = "send_in_flight"
_FLUSHED: Final[str] = "flushed"
_PRESS_REFUSED: Final[str] = "press_refused"
_NOT_FLUSHED: Final[str] = "not_flushed"

# What a send-now answers when mngr refused its key or its typing.
_BLOCKED_STATUS_CODE: Final[int] = 409


class GrokHarnessSession(FileHarnessSession):
    """grok's file session: sends go through the agent's outbox, and stop and send-now cancel the turn through mngr."""

    # The agent's outbox once this session has bound it. Bound on first use rather than at build, which runs under
    # the manager's lock: binding takes the queue's lock, and the queue publishes to the manager while holding it.
    _bound_outbox: GrokOutbox | None

    @classmethod
    def build(cls, deps: SessionDeps) -> "GrokHarnessSession":
        self = cls.__new__(cls)
        self._init_file_session(deps)
        self._bound_outbox = None
        return self

    def ensure_live(self) -> None:
        self._outbox().start()

    def close(self) -> None:
        self._bound_outbox = None
        drop_outbox(self._deps.state_dir)

    def send(self, text: str, message_id: str, is_resent_when_unsure: bool = True) -> SendOutcome:
        """Type the message when mngr reports grok free, hold it while a turn runs, and otherwise give it to mngr's
        own send, which starts grok when it is down."""
        outbox = self._outbox()
        if not (outbox.is_free() or outbox.is_turn_running()):
            return super().send(text, message_id, is_resent_when_unsure)
        try:
            return outbox.send_or_hold(text, is_resent_when_unsure)
        finally:
            self._deps.notify_agents_changed()

    def is_sending(self) -> bool:
        """Whether a typist is at work. Takes no queue lock: another queue's publish asks this for every agent."""
        outbox = self._bound_outbox
        return (outbox is not None and outbox.is_flushing) or super().is_sending()

    def shoulder_tap(
        self,
        agent_info: AgentInfo,
        watcher: AgentSessionWatcher,
        press_chord: Callable[[], bool],
        send_recovery: Callable[[str], bool],
    ) -> ShoulderTapOutcome:
        """Send the held messages now: end the running turn with one Ctrl+C, then type them.

        With no turn running they are typed at once, through mngr's send, which starts grok when it is down. When mngr
        does not yet report grok free after the cancel, or a model-bar pick typed ahead of them stays held, the worker
        types them once it can.
        """
        outbox = self._outbox()
        if not outbox.queue.deliverable_block():
            return ShoulderTapOutcome(status=_NOTHING_QUEUED)
        try:
            with outbox.exclusive_flush() as is_typist:
                if not is_typist:
                    return ShoulderTapOutcome(status=_SEND_IN_FLIGHT)
                self._deps.notify_agents_changed()
                is_turn_cancelled = outbox.is_turn_running()
                is_down = not is_turn_cancelled and not outbox.is_free()
                if is_turn_cancelled:
                    failure = self._deps.press_key_reporting_failure(GROK_CANCEL_KEY)
                    if failure is not None and outbox.is_run_marker_present():
                        return ShoulderTapOutcome(
                            status=_PRESS_REFUSED, error_detail=failure.reason, error_status_code=_BLOCKED_STATUS_CODE
                        )
                outcome = None if is_turn_cancelled and not outbox.is_free() else outbox.type_held()
                if outcome is None:
                    outbox.allow_automatic_retry()
                return ShoulderTapOutcome(
                    status=_FLUSHED, is_agent_started=is_down and outcome is not None and outcome.is_delivered
                )
        except SendFailedError as failure:
            return ShoulderTapOutcome(
                status=_NOT_FLUSHED,
                error_detail=failure.detail,
                error_status_code=_BLOCKED_STATUS_CODE if failure.kind == SendFailureKind.INPUT_BLOCKED else 500,
            )
        finally:
            self._deps.notify_agents_changed()

    def interrupt_to_composer(
        self,
        agent_info: AgentInfo,
        watcher: AgentSessionWatcher,
        restart_process: RestartProcess,
        settle_activity: SettleActivity,
        press_chord: PressChord,
        is_compaction_in_flight: IsCompactionInFlight,
    ) -> str:
        """End the running turn with one Ctrl+C and return every held message nothing is typing.

        A message being typed is left to its typist: mngr presses after it, so its turn is the one cancelled.
        Raises ``AgentInterruptError`` with mngr's reason when it refused the key and the turn runs on; the held
        messages stay held then.
        """
        outbox = self._outbox()
        with outbox.holding_automatic_flushes():
            if outbox.is_turn_running() or outbox.is_flushing:
                failure = self._deps.press_key_reporting_failure(GROK_CANCEL_KEY)
                if failure is None:
                    settle_activity()
                elif outbox.is_run_marker_present():
                    raise AgentInterruptError(failure.reason)
                else:
                    logger.info("grok: no turn of {} was left to cancel: {}", agent_info.name, failure.reason)
            block, _taken = outbox.queue.take_unclaimed()
        return block

    def process_start_token(self) -> str | None:
        return self._outbox().queue.current_session_token()

    def take_returned_block(self) -> str:
        block = self._outbox().queue.take_returned()
        if block:
            self._deps.notify_agents_changed()
        return block

    def switch_options(self) -> tuple[ModelOption, ...]:
        """The Grok models the agent's grok lists, plus a derived option when the live model is not among them."""
        options = agent_model_options(self._deps.state_dir)
        identity = read_model_identity(self._deps.model_state_path)
        if identity is None or match_option(identity, options) is not None:
            return options
        return (*options, derived_option(identity))

    def _outbox(self) -> GrokOutbox:
        """The agent's outbox, bound to this session's capabilities."""
        outbox = self._bound_outbox
        if outbox is None:
            outbox = get_outbox(self._deps.state_dir)
            outbox.bind(
                deliver=self._deps.send_to_harness,
                read_lifecycle_state=self._deps.read_lifecycle_state,
                is_tracked=self._deps.is_tracked,
                publish=self._deps.on_queue_snapshot,
                notify_changed=self._deps.notify_agents_changed,
            )
            self._bound_outbox = outbox
        return outbox
