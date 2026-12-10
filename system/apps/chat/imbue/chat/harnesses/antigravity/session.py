"""antigravity's session: the hold-the-queue send, plus the agent's live model list.

Two reasons this subclass exists.

**Sending.** agy accepts a message mid-turn only by parking it invisibly inside its TUI,
where nothing can observe it and from where agy merges it into one turn. So this session
NEVER types: every message is enqueued, and the watcher's flush worker -- the single typist --
delivers it when no turn is open. See :meth:`send` and
``system/apps/chat/imbue/chat/harnesses/core-contracts/messages-lifecycle-contract-state-of-things.md`` (E12).

**The model chip.** The options are the agent's account's, read from agy (see ``model_list``);
see :meth:`switch_options`, and :meth:`ensure_live` for when they are fetched.
"""

from collections.abc import Callable
from datetime import datetime
from datetime import timezone
from pathlib import Path

from loguru import logger

from imbue.chat.harnesses.antigravity.account_binding import get_agent_account_home
from imbue.chat.harnesses.antigravity.account_binding import get_agent_agy_home
from imbue.chat.harnesses.antigravity.model_list import AgyModelList
from imbue.chat.harnesses.antigravity.model_list import get_agy_model_list
from imbue.chat.harnesses.antigravity.queue_tracker import AntigravityQueueTracker
from imbue.chat.harnesses.antigravity.queue_tracker import get_agent_tracker
from imbue.chat.harnesses.antigravity.queue_tracker import session_token
from imbue.chat.harnesses.antigravity.turn_state import get_turn_state
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import derived_option
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.session import FileHarnessSession
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps


class AntigravityHarnessSession(FileHarnessSession):
    """agy's file session, offering the models the agent's account lists."""

    _model_list_for_home: Callable[[Path], AgyModelList]
    # Keyed by account home, as the list is: a rebind keeps the session but changes the account.
    _first_fetch_requested_homes: set[Path]
    # The unlisted models a fetch has already been started for, so a model that stays unlisted
    # (one Google withdrew while the session runs on) is not fetched for on every sweep.
    _unlisted_models_fetched_for: set[tuple[Path, str]]

    @classmethod
    def build(
        cls, deps: SessionDeps, model_list_for_home: Callable[[Path], AgyModelList] = get_agy_model_list
    ) -> "AntigravityHarnessSession":
        self = cls.__new__(cls)
        self._init_file_session(deps)
        self._model_list_for_home = model_list_for_home
        self._first_fetch_requested_homes = set()
        self._unlisted_models_fetched_for = set()
        return self

    def _model_list(self) -> AgyModelList:
        """The model list of the account the agent runs as now, which a rebind changes."""
        return self._model_list_for_home(get_agent_account_home(self._deps.state_dir))

    def ensure_live(self) -> None:
        """Keep the agent's account's model list in step with the model the agent runs.

        Called when tracking starts and by the manager's periodic sweep, which re-reads the chip
        right after -- so a fetch that lands in the background reaches the bar on a later pass. It
        fetches once when the account has no list yet, and once for each model the agent reports
        that the list does not name: the agent's agy downloaded a newer list, or the agent started
        on a model the last fetch predates.
        """
        if not get_agent_agy_home(self._deps.state_dir).is_dir():
            return
        account_home = get_agent_account_home(self._deps.state_dir)
        model_list = self._model_list_for_home(account_home)
        if not model_list.has_fetched():
            if account_home not in self._first_fetch_requested_homes:
                self._first_fetch_requested_homes.add(account_home)
                model_list.request_refresh()
            return
        identity = read_model_identity(self._deps.model_state_path)
        if identity is None or (account_home, identity.model_id) in self._unlisted_models_fetched_for:
            return
        if match_option(identity, model_list.options()) is None:
            self._unlisted_models_fetched_for.add((account_home, identity.model_id))
            model_list.request_refresh()

    def send(self, text: str, message_id: str, is_resent_when_unsure: bool = True) -> SendOutcome:
        """Hold the message. Always. This session never types into agy.

        Deciding here whether to type meant reading agy's state, releasing the lock (mngr
        re-acquires the same flock, and flock is per open-file-description, so holding it
        across the delegation deadlocks the process against itself), and only then typing --
        a check-then-act whose window was wide enough to land a message in a turn that had
        just started. agy parks such a message invisibly and merges it into the running turn.

        Enqueueing unconditionally removes the decision, and with it the window. One typist
        exists -- the flush worker -- so there is nothing left to race. The chip is published
        inside the tracker's lock before this returns, so the message is on screen from the
        instant it leaves the composer (contract A1a), and the worker is woken in the same
        breath, so an idle agy is typed into immediately.

        Cost, accepted deliberately: a message to an idle agy renders as a queued chip for one
        worker cycle instead of going straight to a turn. Queued is a real backend-reported
        state, so A2/A3b permit it, and it is strictly better A1a than the previous behaviour,
        where nothing represented the message until its turn committed.
        """
        # How it is PRESENTED depends on whether anything is actually in its way. With one
        # typist, a message accepted against an idle agy is not parked -- the worker was woken
        # inside the enqueue and is about to type it -- so it reads "Sending...", not as a
        # queued chip. Reporting Queued there tells the user a message is waiting when it is
        # already on its way, and flashes the shoulder-tap button on every ordinary send.
        is_turn_open = get_turn_state(self._deps.state_dir.name).is_hold_required(self._deps.state_dir)
        queue = self._queue()
        # Held for the process running now, by its start marker: this send may have just started it.
        queue.set_session(session_token(self._deps.state_dir))
        queue.enqueue(text, _now_iso(), is_turn_open=is_turn_open)
        self._deps.notify_agents_changed()
        logger.debug("antigravity: holding a message for the flush worker ({})", message_id)
        return SendOutcome.OK

    def is_sending(self) -> bool:
        """Whether anything is in flight, so the shoulder-tap must be withheld.

        With one typist this is exactly "a flush has entries claimed". The base's
        ``SendingRegistry`` is still consulted, because this class no longer records into it
        but the base's own send path would -- keeping both means the gate cannot silently
        regress if a direct send is ever reintroduced.
        """
        return self._queue().is_sending() or super().is_sending()

    def take_returned_block(self) -> str:
        block = self._queue().take_returned()
        if block:
            self._deps.notify_agents_changed()
        return block

    # ``in_flight_block`` is deliberately NOT overridden. Claimed entries stay in the queue --
    # that is what keeps them on screen -- so stop already accounts for them there, and
    # returning them here too would put every flushing message into the composer twice.

    def _queue(self) -> AntigravityQueueTracker:
        """The agent's tracker -- the same instance the watcher reads (see queue_tracker).

        Keyed by the state dir's own name, which IS the agent id (mngr lays agents out as
        ``<host_dir>/agents/<agent_id>``); SessionDeps carries no id of its own.
        """
        return get_agent_tracker(self._deps.state_dir.name, self._deps.state_dir)

    def switch_options(self) -> tuple[ModelOption, ...]:
        """The account's last-fetched models, plus a derived option when the LIVE model is not among them.

        Until a fetch lists the model (see :meth:`ensure_live`), and for a session still on a model
        Google has withdrawn, the derived option keeps the chip readable instead of the shrug.
        """
        options = self._model_list().options()
        identity = read_model_identity(self._deps.model_state_path)
        if identity is None or match_option(identity, options) is not None:
            return options
        return (*options, derived_option(identity))


def _now_iso() -> str:
    """The enqueue timestamp, in the same ISO/Z shape the other harnesses' entries carry."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
