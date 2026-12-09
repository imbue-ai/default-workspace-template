"""grok's model catalog, the models grok lists for the account it signs in to, and its model resolver.

The picker offers the Grok models of the list grok keeps in its home's model cache: an agent's own, refreshed by the
grok it runs, and an account's, which `grok models` writes. Until a home lists one, the catalog stands in: the models
built into the grok binary the workspace pins.
"""

import json
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from typing import Final

from loguru import logger
from pydantic import AliasPath
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import ValidationError

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.grok.account_models import GrokAccountProbeError
from imbue.chat.harnesses.grok.account_models import MODELS_CACHE_RELATIVE_PATH
from imbue.chat.harnesses.grok.account_models import refresh_grok_account_models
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
from imbue.mngr.utils.file_utils import read_json_dict
from imbue.mngr_grok.grok_config import GROK_HOME_RELATIVE_PATH

# `default_models.json` as the pinned grok binary embeds it.
BINARY_DEFAULT_MODELS_PATH: Final[Path] = Path(__file__).parent / "binary_default_models_v2_0_13.json"

# The model settings `/effort` sets, by the ids the model list gives them.
_EFFORT_SETTING_IDS: Final[frozenset[str]] = frozenset(("reasoning_effort", "effort", "reasoning"))
# A level the model list spells differently from `/effort` and grok's status line.
_EFFORT_LEVEL_BY_LISTED_VALUE: Final[Mapping[str, str]] = {"extra-high": "xhigh"}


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
    picker_mode=PickerMode.DYNAMIC,
    powered_by_text="Powered by Grok Build",
    native_atomic_shoulder_tap_possible=True,
)


class _ListedEntry(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _ListedSettingValue(_ListedEntry):
    value: str


class _ListedSetting(_ListedEntry):
    id: str
    values: tuple[_ListedSettingValue, ...] = Field(
        default=(), validation_alias=AliasPath("parameterType", "enumParameter", "values")
    )


class _ListedVariantSetting(_ListedEntry):
    id: str
    value: str


class _ListedVariant(_ListedEntry):
    settings: tuple[_ListedVariantSetting, ...] = Field(default=(), alias="parameterValues")
    is_default: bool | None = Field(default=None, alias="isDefaultNonMaxConfig")


class _ListedModel(_ListedEntry):
    """One entry of the model list grok caches for a Cursor sign-in."""

    name: str
    display_name: str = Field(alias="clientDisplayName")
    settings: tuple[_ListedSetting, ...] = Field(default=(), alias="parameterDefinitions")
    variants: tuple[_ListedVariant, ...] = ()


def _effort_level(listed_value: str) -> str:
    return _EFFORT_LEVEL_BY_LISTED_VALUE.get(listed_value, listed_value)


def _listed_model_option(model: _ListedModel) -> ModelOption:
    effort_setting = next(
        (setting for setting in model.settings if setting.id in _EFFORT_SETTING_IDS and setting.values), None
    )
    if effort_setting is None:
        efforts: tuple[EffortChoice, ...] = ()
        default_effort = None
    else:
        efforts = tuple(EffortChoice(level=_effort_level(choice.value)) for choice in effort_setting.values)
        default_variant = next((variant for variant in model.variants if variant.is_default), None)
        default_value = (
            None
            if default_variant is None
            else next((each.value for each in default_variant.settings if each.id == effort_setting.id), None)
        )
        default_effort = None if default_value is None else _effort_level(default_value)
    return ModelOption(
        id=model.name,
        label=model.display_name,
        efforts=efforts,
        default_effort=default_effort,
        supports_fast=False,
        # grok's composer turns `/model <id>` into its own model picker when the id is also the model's name.
        in_picker=model.name.casefold() != model.display_name.casefold(),
    )


def build_listed_model_options(models_cache: Mapping[str, Any]) -> tuple[ModelOption, ...]:
    """One option per model of grok's cached model list, in its order, with the efforts `/effort` takes for it.

    An entry not in the shape of a Cursor sign-in's list is skipped, and a document with no such list gives none.
    """
    entries = models_cache.get("models")
    if not isinstance(entries, Mapping):
        return ()
    options: list[ModelOption] = []
    for entry in entries.values():
        try:
            options.append(_listed_model_option(_ListedModel.model_validate(entry)))
        except ValidationError as e:
            logger.debug("grok: skipping a model-list entry not in the expected shape ({})", e)
    return tuple(options)


def _is_grok_model(option: ModelOption) -> bool:
    """Whether ``option`` is a Grok model, the only models a grok chat offers."""
    return option.id.startswith("grok-")


def read_listed_model_options(grok_home: Path) -> tuple[ModelOption, ...]:
    """The options of the Grok models in the list cached under ``grok_home``, or none when it lists none."""
    listed = build_listed_model_options(read_json_dict(grok_home / MODELS_CACHE_RELATIVE_PATH))
    return tuple(option for option in listed if _is_grok_model(option))


def agent_model_options(agent_state_dir: Path) -> tuple[ModelOption, ...]:
    """The Grok models the agent's grok lists, or the catalog's while its home lists none."""
    return read_listed_model_options(agent_state_dir / GROK_HOME_RELATIVE_PATH) or GROK_CATALOG.options


class GrokModelResolver(HarnessModelResolver):
    """Switches a grok agent by holding its `/model` and `/effort` for the outbox's typist."""

    _state_dir: Path

    @classmethod
    def build(cls, agent_info: AgentInfo) -> "GrokModelResolver":
        self = cls.__new__(cls)
        self._state_dir = agent_info.agent_state_dir
        return self

    @classmethod
    def list_account_options(
        cls, account_dir: Path, probe: Callable[[Path], None] = refresh_grok_account_models
    ) -> tuple[ModelOption, ...]:
        """The Grok models ``account_dir`` offers, as `grok models` lists them for it, else as it last listed them,
        else the catalog's."""
        try:
            probe(account_dir)
        except GrokAccountProbeError as e:
            logger.warning("Reading the last model list of grok account {}: {}", account_dir.name, e)
        return read_listed_model_options(account_dir) or GROK_CATALOG.options

    def list_offered_options(self) -> tuple[ModelOption, ...]:
        return agent_model_options(self._state_dir)

    def switch(self, identity: ModelIdentity, axes: frozenset[ModelAxis], send: Callable[[str], bool]) -> SwitchResult:
        # Not typed through ``send``: the outbox is grok's only typist.
        outbox = get_outbox(self._state_dir)
        if ModelAxis.MODEL in axes:
            outbox.hold_control_command(GrokControlCommand(kind=GrokControlCommandKind.MODEL, value=identity.model_id))
        if ModelAxis.EFFORT in axes and identity.effort is not None:
            outbox.hold_control_command(GrokControlCommand(kind=GrokControlCommandKind.EFFORT, value=identity.effort))
        return SwitchResult(ok=True)
