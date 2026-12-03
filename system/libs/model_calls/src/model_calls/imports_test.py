"""Importing ``model_calls.ai`` loads neither mngr, nor the chat app, nor the packages an API-key call needs."""

import json
import subprocess
import sys
from typing import Final

_PRINT_LOADED_MODULES: Final = (
    "import json, sys, model_calls.ai; print(json.dumps(sorted(sys.modules)))"
)


def _is_under(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def test_importing_ai_in_a_fresh_interpreter_loads_no_mngr_chat_litellm_or_openai() -> (
    None
):
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _PRINT_LOADED_MODULES],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    loaded = json.loads(completed.stdout)

    assert "model_calls.ai" in loaded
    assert [
        module
        for module in loaded
        if any(
            _is_under(module, package)
            for package in ("imbue.mngr", "imbue.chat", "litellm", "openai")
        )
    ] == []
