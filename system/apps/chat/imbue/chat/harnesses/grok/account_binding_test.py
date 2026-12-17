import tomllib
from pathlib import Path

import pytest
from ai_integration.harnesses.grok.runner import grok_environment

from imbue.chat.harnesses.account_binding import BindingError
from imbue.chat.harnesses.grok.account_binding import GrokAccountBinding
from imbue.mngr_grok.grok_config import build_pinned_grok_environment


def test_an_agent_is_bound_by_the_credential_file_alone(tmp_path: Path) -> None:
    """A GROK_HOME here would move the agent off the per-agent home mngr provisions for it."""
    binding = GrokAccountBinding()

    assert binding.create_args(tmp_path, tmp_path / "agent") == ["--env", f"GROK_AUTH_PATH={tmp_path / 'auth.json'}"]
    default = binding.default_create_binding(tmp_path)
    assert (default.env, default.provision_commands) == ((f"GROK_AUTH_PATH={tmp_path / 'auth.json'}",), ())
    assert binding.credential_paths(tmp_path) == (tmp_path / "auth.json",)


def test_a_cli_run_on_the_account_drops_the_servers_own_grok_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY", "GROK_AUTH_PATH", "CURSOR_API_KEY", "CURSOR_AUTH_TOKEN"):
        monkeypatch.setenv(name, "the-servers-own")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = GrokAccountBinding().process_env(tmp_path)

    assert {name: env.get(name) for name in ("XAI_API_KEY", "GROK_CODE_XAI_API_KEY", "CURSOR_API_KEY")} == {
        "XAI_API_KEY": None,
        "GROK_CODE_XAI_API_KEY": None,
        "CURSOR_API_KEY": None,
    }
    assert "CURSOR_AUTH_TOKEN" not in env
    assert (env["PATH"], env["GROK_AUTH_PATH"], env["GROK_HOME"]) == (
        "/usr/bin:/bin",
        str(tmp_path / "auth.json"),
        str(tmp_path),
    )
    assert (env["GROK_SIGN_IN_CHOOSER"], env["NO_OPEN_BROWSER"]) == ("false", "1")


def test_seeding_pins_the_account_home_and_keeps_its_consent_answers(tmp_path: Path) -> None:
    """mngr copies the consent answers in this config.toml into every agent it provisions on the account."""
    (tmp_path / "config.toml").write_text("[consent.answers.example]\naccepted = true\n")

    GrokAccountBinding().seed_account(tmp_path, tmp_path / "work")

    config = tomllib.loads((tmp_path / "config.toml").read_text())
    assert config["consent"]["answers"]["example"] == {"accepted": True}
    assert config["cli"]["auto_update"] is False


def test_a_grok_agent_is_never_rebound_in_place(tmp_path: Path) -> None:
    with pytest.raises(BindingError):
        GrokAccountBinding().rebind_agent(tmp_path, tmp_path / "agent")


def test_a_grok_the_ai_library_runs_has_every_pin_mngr_sets_on_an_isolated_grok(tmp_path: Path) -> None:
    """ai_integration keeps its own copy of mngr's grok pins, since it must not import mngr; this holds the copy to them."""
    grok_home = tmp_path / "home"

    environment = grok_environment(tmp_path / "x1", grok_home, {})

    pins = build_pinned_grok_environment(grok_home=grok_home, is_isolated_from_claude_config=True)
    assert pins.items() <= environment.items()
