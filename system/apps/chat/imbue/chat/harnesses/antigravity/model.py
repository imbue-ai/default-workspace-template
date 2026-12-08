"""antigravity's model resolver: the models an agent's account lists, and how a pick reaches agy.

The options are read from agy itself (see ``model_list``). The bar drives agy with
``/model <slug>``, which switches the running session in place. agy names a model at an effort by
suffixing the effort to the base slug (``gemini-4-hydrogen`` at ``low`` is ``gemini-4-hydrogen-low``), so
one command sets both axes. agy has no fast mode.

The command is never typed by the switch request itself. agy is driven by one typist -- the
watcher's flush worker (see ``queue_tracker.py``) -- which types it once no turn is open: a
command typed into a live turn lands in whatever agy is showing, which can be a dialog.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Final

from loguru import logger

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.account_binding import get_agent_account_home
from imbue.chat.harnesses.antigravity.model_list import AgyModelList
from imbue.chat.harnesses.antigravity.model_list import get_agy_model_list
from imbue.chat.harnesses.antigravity.queue_tracker import get_agent_tracker
from imbue.chat.harnesses.model import EffortChoice
from imbue.chat.harnesses.model import HarnessCatalog
from imbue.chat.harnesses.model import HarnessModelResolver
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import PickerMode
from imbue.chat.harnesses.model import SwitchMode
from imbue.chat.harnesses.model import SwitchResult

# agy writes its live state at the agent state-dir root (the statusline command runs with
# MNGR_AGENT_STATE_DIR), so the shared reader/watch path needs no subdirectory.
ANTIGRAVITY_STATE_RELATIVE_PATH: Final[Path] = Path(".")

# agy has no list of its own to ship: the models come from the account (see ``model_list``), so the
# options are per agent and the picker fetches them each time it opens.
ANTIGRAVITY_CATALOG: Final[HarnessCatalog] = HarnessCatalog(
    options=(),
    # The chip moves on the click and settles once the statusline reports the new model, which
    # for a pick made mid-turn is after the turn ends.
    switch_mode=SwitchMode.EAGER_THEN_RECONCILE,
    picker_mode=PickerMode.DYNAMIC,
    powered_by_text="Powered by Antigravity",
    # agy's tap does not restart: it ends the turn with Escape and then delivers the block we
    # were holding, so the entries never blink out (contract E1). Codex's shape, not claude's.
    native_atomic_shoulder_tap_possible=True,
)


def derived_option(identity: ModelIdentity) -> ModelOption:
    """An option for a model the agent reports that its last-fetched list does not name.

    agy reports a display name, so it is the label as it stands. The model's reported effort is
    its one declared effort, which matches the live read without offering an effort control that
    could name a level the model does not have. Not offered in the picker: it keeps the chip
    readable until a fetch lists the model, or for a session still on a model Google withdrew.
    """
    return ModelOption(
        id=identity.model_id,
        label=identity.model_id,
        harness_reported_model_id=identity.model_id,
        efforts=(EffortChoice(level=identity.effort),) if identity.effort is not None else (),
        supports_fast=False,
        in_picker=False,
    )


def model_command(identity: ModelIdentity) -> str:
    """The agy slash command that puts a session on ``identity``'s model at its effort."""
    if identity.effort is None:
        return f"/model {identity.model_id}"
    return f"/model {identity.model_id}-{identity.effort}"


class AntigravityModelResolver(HarnessModelResolver):
    """Offers an agy agent the models its account lists, and switches it by holding a ``/model`` command."""

    _agent_id: str
    _state_dir: Path
    _model_list: AgyModelList

    @classmethod
    def build(
        cls, agent_info: AgentInfo, model_list_for_home: Callable[[Path], AgyModelList] = get_agy_model_list
    ) -> "AntigravityModelResolver":
        self = cls.__new__(cls)
        self._agent_id = agent_info.id
        self._state_dir = agent_info.agent_state_dir
        # Resolved per build (the route builds one per request), so a rebind's new account is the one asked.
        self._model_list = model_list_for_home(get_agent_account_home(agent_info.agent_state_dir))
        return self

    @classmethod
    def list_account_options(
        cls, account_dir: Path, model_list_for_home: Callable[[Path], AgyModelList] = get_agy_model_list
    ) -> tuple[ModelOption, ...]:
        """The models ``account_dir`` lists, asked of an agy signed in as that account (its folder is its HOME)."""
        return model_list_for_home(account_dir).offer()

    def list_offered_options(self) -> tuple[ModelOption, ...]:
        return self._model_list.offer()

    def switch(self, identity: ModelIdentity, axes: frozenset[ModelAxis], send: Callable[[str], bool]) -> SwitchResult:
        # Not through ``send``, which types now whatever agy is doing (see the module docstring).
        if ModelAxis.MODEL not in axes and ModelAxis.EFFORT not in axes:
            return SwitchResult(ok=True)
        if identity.model_id not in {option.id for option in self._model_list.options()}:
            # A pick can only name an unlisted model through `derived_option`, which is in the
            # option set only while the agent reports that model at that effort, so the agent is
            # already on it. Its id is a display name, which `/model` would not accept.
            logger.debug("antigravity: {} already runs the unlisted model {!r}", self._agent_id, identity.model_id)
            return SwitchResult(ok=True)
        get_agent_tracker(self._agent_id, self._state_dir).request_model_command(model_command(identity))
        return SwitchResult(ok=True)
