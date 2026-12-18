"""The pi model catalog, built from the provider data of the ``pi`` on PATH.

The workspace image bakes a pi, so these run there; where none is installed they skip.
"""

import json
import re
from pathlib import Path
from typing import Any
from typing import Final

from ai_integration.account_calls import DEFAULT_PI_MODELS

from imbue.chat.harnesses.pi_coding.model import build_catalog

_SEED_SCRIPT: Final[Path] = Path(__file__).resolve().parents[5] / "system" / "scripts" / "seed_home_skeleton.sh"
_SEEDED_DEFAULT: Final[re.Pattern[str]] = re.compile(r'defaultProvider: "([^"]+)", defaultModel: "([^"]+)"')
# What pi-ai puts before a model's id in the key it files the model under, for each of its model types.
_TYPE_KEY_PREFIXES: Final[tuple[str, ...]] = ("chat:", "image:", "classifier:")


def _installed_models(data_dir: Path) -> list[dict[str, Any]]:
    """Every model in the installed pi's provider data, whatever key it is filed under."""
    return [
        model
        for path in sorted(data_dir.glob("*.json"))
        if not path.name.startswith(".")
        for models_by_key in json.loads(path.read_text()).values()
        for model in models_by_key.values()
    ]


def _catalog_tags(data_dir: Path) -> list[str]:
    return [option.id for option in build_catalog(data_dir).options]


def test_the_installed_pi_catalog_is_its_chat_models_each_under_its_own_id(
    installed_pi_provider_data_dir: Path,
) -> None:
    chat_tags = {
        f"{model['provider']}/{model['id']}"
        for model in _installed_models(installed_pi_provider_data_dir)
        if model.get("type", "chat") == "chat"
    }

    catalog_tags = set(_catalog_tags(installed_pi_provider_data_dir))

    assert chat_tags
    assert sorted(catalog_tags - chat_tags) == []
    assert sorted(chat_tags - catalog_tags) == []


def test_no_tag_of_the_installed_pi_catalog_carries_a_model_type(installed_pi_provider_data_dir: Path) -> None:
    model_ids = [tag.partition("/")[2] for tag in _catalog_tags(installed_pi_provider_data_dir)]

    assert model_ids
    assert [model_id for model_id in model_ids if model_id.startswith(_TYPE_KEY_PREFIXES)] == []


def test_the_installed_pi_catalog_holds_the_default_model_the_workspace_seeds(
    installed_pi_provider_data_dir: Path,
) -> None:
    seeded = _SEEDED_DEFAULT.search(_SEED_SCRIPT.read_text())
    assert seeded is not None, f"no seeded pi default model found in {_SEED_SCRIPT.name}"

    assert "/".join(seeded.groups()) in _catalog_tags(installed_pi_provider_data_dir)


def test_the_installed_pi_catalog_holds_every_default_model_of_a_pi_account(
    installed_pi_provider_data_dir: Path,
) -> None:
    catalog_tags = set(_catalog_tags(installed_pi_provider_data_dir))

    missing = sorted(
        f"{provider}/{model}"
        for provider, model in DEFAULT_PI_MODELS.items()
        if f"{provider}/{model}" not in catalog_tags
    )

    assert missing == []
