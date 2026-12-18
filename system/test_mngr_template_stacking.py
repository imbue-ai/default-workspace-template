"""Verify that ``.mngr/settings.toml`` create-templates compose as expected.

The Imbue Studio DEFAULT_WORKSPACE_TEMPLATE setup runs ``mngr create --template main --template <mode>``
and relies on the fact that tuple-typed options (e.g. ``extra_provision_command``)
concatenate when multiple templates stack, while scalar-typed options (e.g.
``provider``) get overridden by the latter template.

If that behaviour ever regresses in mngr, the per-mode provisioning
on Imbue Studio hosts silently loses either the shared ``main`` setup (e.g. the
default tmux config) or the mode-specific commands. These tests pin the
contract.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
import tomlkit
from click.core import ParameterSource
from imbue.mngr.cli.common_opts import apply_create_template
from imbue.mngr.config.data_types import CreateTemplate, CreateTemplateName, MngrConfig
from imbue.mngr.main import get_or_create_plugin_manager
from mngr_cli_contract.contract import assert_mngr_settings_valid

_REPO_ROOT = Path(__file__).parents[1]
_SETTINGS_PATH = _REPO_ROOT / ".mngr" / "settings.toml"
_TMUX_MARKER = ".tmux.conf"


def _load_create_templates() -> dict[CreateTemplateName, CreateTemplate]:
    """Read .mngr/settings.toml and return its create_templates as CreateTemplate objects."""
    raw = tomlkit.parse(_SETTINGS_PATH.read_text()).unwrap()
    raw_templates: dict[str, dict[str, Any]] = raw.get("create_templates", {})
    return {
        CreateTemplateName(name): CreateTemplate.model_construct(options=dict(opts))
        for name, opts in raw_templates.items()
    }


def _make_ctx(params: dict[str, Any]) -> click.Context:
    ctx = click.Context(click.Command("create"))
    ctx.params = params
    for name in params:
        ctx.set_parameter_source(name, ParameterSource.DEFAULT)
    return ctx


def _apply(
    template_names: tuple[str, ...],
    *,
    extra_param_defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    templates = _load_create_templates()
    config = MngrConfig(prefix="mngr-", create_templates=templates)
    params: dict[str, Any] = {
        "template": template_names,
        # tuple-typed CLI options that templates may set
        "extra_provision_command": (),
        "extra_window": (),
        "env": (),
        "pass_env": (),
        "pass_host_env": (),
        "build_arg": (),
        "start_arg": (),
        "setting": (),
        "agent_args": (),
        # scalar-typed CLI options that templates may set
        "type": None,
        "provider": None,
        "target_path": None,
        "worktree_base_folder": None,
        "idle_mode": None,
        "message": None,
        "name": "default",
    }
    params.update(extra_param_defaults or {})
    ctx = _make_ctx(params)
    return apply_create_template(ctx, ctx.params.copy(), config)


def test_main_template_writes_default_tmux_conf() -> None:
    """The shared `main` template provisions a default ~/.tmux.conf."""
    result = _apply(("main",))
    tmux_commands = [
        cmd for cmd in result["extra_provision_command"] if _TMUX_MARKER in cmd
    ]
    assert len(tmux_commands) == 1, (
        f"expected exactly one tmux-conf provisioning command from main, got {tmux_commands!r}"
    )
    only_command = tmux_commands[0]
    assert "set -g alternate-screen off" in only_command
    assert "set -g mouse on" in only_command


def test_main_extra_provision_command_stacks_with_lima() -> None:
    """`main` + `lima`: lima runs the agent directly in the VM as root, so it runs
    the shared DEFAULT_WORKSPACE_TEMPLATE setup scripts via its own `extra_provision_command`. Those must
    stack *after* main's (the timeline is main's tmux config, then the setup
    scripts), and main's command must be preserved.
    """
    result = _apply(("main", "lima"))
    commands = result["extra_provision_command"]
    # main's tmux config still runs.
    assert any(_TMUX_MARKER in cmd for cmd in commands)
    # lima adds the three shared setup scripts, in order, after main's command.
    setup_scripts = ["setup_system.sh", "install_dependencies.sh", "build_workspace.sh"]
    script_positions = [
        next((idx for idx, cmd in enumerate(commands) if script in cmd), -1)
        for script in setup_scripts
    ]
    assert all(pos >= 0 for pos in script_positions), (
        f"missing a lima setup script in {commands!r}"
    )
    assert script_positions == sorted(script_positions), (
        f"lima setup scripts out of order in {commands!r}"
    )
    tmux_position = next(idx for idx, cmd in enumerate(commands) if _TMUX_MARKER in cmd)
    assert tmux_position < script_positions[0], (
        "main's tmux command must run before lima's setup scripts"
    )


def test_main_extra_provision_command_present_for_docker_mode() -> None:
    """`main` + `docker`: docker has no `extra_provision_command` of its own, so only main's runs."""
    result = _apply(("main", "docker"))
    commands = result["extra_provision_command"]
    assert any(_TMUX_MARKER in cmd for cmd in commands)


def test_docker_template_hardens_start_args_and_drops_sys_ptrace() -> None:
    """`main` + `docker`: hardened for untrusted agents -- blocks privilege
    escalation and no longer grants the SYS_PTRACE capability. (The gVisor
    runtime is opt-in via the separate `docker_runsc` template overlay -- which
    flips the provider's `docker_runtime` to runsc through a template setting --
    rather than this base `docker` template, so it's not asserted here.)"""
    result = _apply(("main", "docker"))
    # no-new-privileges hardening rides on start_arg (a `docker run` flag).
    assert "--security-opt=no-new-privileges" in result["start_arg"]
    # The SYS_PTRACE capability grant was removed (gVisor is the boundary now).
    assert "--cap-add=SYS_PTRACE" not in result["start_arg"]
    assert "--cap-add=SYS_PTRACE" not in result["build_arg"]


def test_lima_and_modal_give_the_host_env_the_workspace_home() -> None:
    """`main` + `lima` and `main` + `modal`: the host env names HOME=/home/user,
    root's passwd home, on top of the host env `[commands.create]` supplies.

    Without it, every agent on those providers keeps the HOME=/root that sshd
    gave the connection mngr provisions over, while later logins get /home/user.
    """
    base_host_env = ("IS_SANDBOX=1",)
    for mode in ("lima", "modal"):
        result = _apply(
            ("main", mode), extra_param_defaults={"host_env": base_host_env}
        )
        host_env = tuple(result["host_env"])
        assert "HOME=/home/user" in host_env, f"{mode}: {host_env!r}"
        assert host_env[: len(base_host_env)] == base_host_env, f"{mode}: {host_env!r}"


def test_scalar_template_options_override_rather_than_stack() -> None:
    """Scalar-typed options (e.g. provider) get overridden by the latter template."""
    result = _apply(("main", "docker"))
    assert result["provider"] == "docker"
    assert result["target_path"] == "/home/user/workspace/"


def test_worker_template_installs_no_worker_skill_and_keeps_the_venv() -> None:
    """A `-t worker` create installs nothing into the worker's skill tree.

    The generic harden worker is a tracked skill (`.agents/skills/harden-worker/`,
    invoked by name from the lead's task file), so the checkout every worker
    already has carries it. A provisioning step that copies a worker skill in
    must not creep back: an installed copy is scratch the checkout does not
    track, which a worker's broad `git add` would carry onto its branch. What
    the template must still do is link and converge the worker's venv and mark
    the agent's role. Its Claude plugins load in place from the pinned local
    marketplaces, with nothing to install."""
    result = _apply(("worker",))
    commands = result["extra_provision_command"]
    assert not any("install_worker_skills.sh" in cmd for cmd in commands), (
        f"the worker template must not install a worker skill, got {commands!r}"
    )
    assert (
        "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure . "
        "$(python3 system/scripts/workspace_bare_scripts/user_packages.py list) ; "
        "uv sync --all-packages --frozen"
    ) in commands
    assert "MNGR_AGENT_ROLE=worker" in result["env"]


def _apply_custom() -> dict[str, Any]:
    """Apply the custom template on a resolved claude --type (the chat-app launcher always
    passes one). Routing the template's role keys to the resolved agent type needs mngr's
    agent-config plugins registered, hence the plugin manager."""
    get_or_create_plugin_manager()
    return _apply(("custom",), extra_param_defaults={"type": "claude"})


def test_custom_template_marks_the_agent_role_and_keeps_every_harness_launchable() -> (
    None
):
    """A `-t custom` create works outside a checkout of this template.

    The role marker drives tooling that tells agent kinds apart, and the absolute
    launch-command overrides are what keep a custom agent launchable from a work
    dir that has no `system/` tree of its own (the agent-type defaults are
    ${MNGR_AGENT_WORK_DIR}-relative).
    """
    result = _apply_custom()
    assert "MNGR_AGENT_ROLE=custom" in result["env"]
    settings = result["setting"]
    command_overrides = [entry for entry in settings if ".command=" in entry]
    assert len(command_overrides) == 6, (
        f"one launch-command override per harness, got {command_overrides!r}"
    )
    assert all("/home/user/workspace/" in entry for entry in command_overrides)
    # Claude keeps permission bypass but regains its native planning/todo tools.
    cli_args_overrides = [
        entry for entry in settings if entry.startswith("agent_types.claude.cli_args=")
    ]
    assert len(cli_args_overrides) == 1
    assert "--dangerously-skip-permissions" in cli_args_overrides[0]
    assert "--disallowed-tools" not in cli_args_overrides[0]


def test_custom_template_replaces_the_workspace_prompt_with_the_custom_block() -> None:
    """Each harness's workspace prompt block (tk, .agents/skills, data/memories) is
    cleared by a bare assign, and the custom context block is routed afterwards as an
    extend on the resolved type -- so the final prompt is exactly the custom block.
    The assign must come before the extend in the settings list, since mngr applies
    them in order.
    """
    result = _apply_custom()
    settings = list(result["setting"])
    clear_idx = settings.index("agent_types.claude.append_system_prompt=[]")
    routed_idx = next(
        idx
        for idx, entry in enumerate(settings)
        if entry.startswith("agent_types.claude.append_system_prompt__extend=")
    )
    assert clear_idx < routed_idx, (
        "the clearing assign must precede the routed custom block"
    )
    assert "Custom coding agent context" in settings[routed_idx]
    # Codex's provisioning is repointed at the absolute script path for the same reason
    # as the launch commands.
    provision_overrides = [
        entry
        for entry in settings
        if entry.startswith("agent_types.codex.extra_provision_command=")
    ]
    assert provision_overrides == [
        'agent_types.codex.extra_provision_command=["bash /home/user/workspace/system/scripts/codex_update_plugin.sh"]'
    ]


def test_custom_template_settings_resolve_against_the_live_mngr_config() -> None:
    """Every -S entry the custom template contributes must resolve against mngr's
    config model, or the first `-t custom` create fails outright in a workspace."""
    result = _apply_custom()
    assert_mngr_settings_valid(result["setting"])


def test_chat_template_marks_the_agent_role() -> None:
    """The finish-notification hooks gate positively on `MNGR_AGENT_ROLE=chat`.

    They stay silent for anything else, so a chat that stopped carrying the
    role would simply never remind its agent to tell the user it finished --
    a silent loss, which is what this pins. The role also has to survive the
    `fast` template the chat app stacks on top.
    """
    assert "MNGR_AGENT_ROLE=chat" in _apply(("chat",))["env"]
    assert "MNGR_AGENT_ROLE=chat" in _apply(("chat", "fast"))["env"]
