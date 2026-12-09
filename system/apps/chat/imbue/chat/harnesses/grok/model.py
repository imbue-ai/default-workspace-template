"""grok's model catalog, the built-in models of the grok binary the workspace pins, and its model resolver."""

import json
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Final

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.grok.outbox import GrokControlCommand
from imbue.chat.harnesses.grok.outbox import GrokControlCommandKind
from imbue.chat.harnesses.grok.outbox import get_outbox
from imbue.chat.harnesses.model import EffortChoice
from imbue.chat.harnesses.model import HarnessCatalog
from imbue.chat.harnesses.model import HarnessModelResolver
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import PickerMode
from imbue.chat.harnesses.model import SwitchMode
from imbue.chat.harnesses.model import SwitchResult
from imbue.imbue_common.pure import pure

# `default_models.json` as the pinned grok binary embeds it.
BINARY_DEFAULT_MODELS_PATH: Final[Path] = Path(__file__).parent / "binary_default_models_v2_0_13.json"


@pure
def build_catalog_options(default_models: Mapping[str, Any]) -> tuple[ModelOption, ...]:
    """One option per model in grok's default-models document, with the efforts it declares, lowest first."""
    return tuple(
        ModelOption(
            id=model["id"],
            label=model["name"],
            # grok declares a model's efforts highest first.
            efforts=tuple(
                EffortChoice(level=effort["value"]) for effort in reversed(model.get("reasoning_efforts", ()))
            ),
            default_effort=model.get("reasoning_effort"),
            supports_fast=False,
        )
        for model in default_models["models"]
    )


GROK_CATALOG: Final[HarnessCatalog] = HarnessCatalog(
    options=build_catalog_options(json.loads(BINARY_DEFAULT_MODELS_PATH.read_text())),
    switch_mode=SwitchMode.EAGER_THEN_RECONCILE,
    picker_mode=PickerMode.LIST,
    powered_by_text="Powered by Grok Build",
    native_atomic_shoulder_tap_possible=True,
)


class GrokModelResolver(HarnessModelResolver):
    """Switches a grok agent by holding its `/model` and `/effort` for the outbox's typist."""

    _state_dir: Path

    @classmethod
    def build(cls, agent_info: AgentInfo) -> "GrokModelResolver":
        self = cls.__new__(cls)
        self._state_dir = agent_info.agent_state_dir
        return self

    def switch(self, identity: ModelIdentity, axes: frozenset[ModelAxis], send: Callable[[str], bool]) -> SwitchResult:
        # Not typed through ``send``: the outbox is grok's only typist.
        outbox = get_outbox(self._state_dir)
        if ModelAxis.MODEL in axes:
            outbox.hold_control_command(GrokControlCommand(kind=GrokControlCommandKind.MODEL, value=identity.model_id))
        if ModelAxis.EFFORT in axes and identity.effort is not None:
            outbox.hold_control_command(GrokControlCommand(kind=GrokControlCommandKind.EFFORT, value=identity.effort))
        return SwitchResult(ok=True)
