"""Tests for fetch_mngr_assets.sh retrying a fetch the latchkey gateway refused."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
# Nothing listens on port 1, so every fetch sent through this gateway fails, naming it.
_DEAD_GATEWAY = "http://127.0.0.1:1"
_ASSETS = {
    "apps/minds/imbue/minds/desktop_client/static/embed.js": "// embed\n",
    "apps/minds/electron/link-externality-vectors.json": "[]\n",
    "style_guide.md": "# style\n",
    "skill_authoring_guide.md": "# skills\n",
    "apps/minds/imbue/minds/desktop_client/workspace_profile_contract.json": "{}\n",
    "apps/minds/imbue/minds/workspace_programs/workspace_command_contract.json": "{}\n",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def _workspace_pinning_a_mirror(root: Path) -> tuple[Path, str]:
    """A workspace holding the real scripts, whose pin names ``https://github.com/imbue-ai/mngr``
    at a commit of a local bare mirror carrying every asset path; and that commit."""
    mngr = root / "gh" / "imbue-ai" / "mngr"
    mngr.mkdir(parents=True)
    _git(root, "init", "--bare", "-q", "-b", "main", str(mngr))
    seed = root / "seed"
    _git(root, "clone", "-q", str(mngr), str(seed))
    for relative, content in _ASSETS.items():
        (seed / relative).parent.mkdir(parents=True, exist_ok=True)
        (seed / relative).write_text(content, encoding="utf-8")
    _git(seed, "add", ".")
    _git(
        seed,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@e",
        "commit",
        "-q",
        "-m",
        "assets",
    )
    rev = _git(seed, "rev-parse", "HEAD")
    _git(seed, "push", "-q", "origin", "main")

    workspace = root / "workspace"
    scripts = workspace / "system" / "scripts"
    (scripts / "workspace_bare_scripts").mkdir(parents=True)
    for relative in (
        "fetch_mngr_assets.sh",
        "_mngr_git_auth.sh",
        "workspace_bare_scripts/list_mngr_plugins.py",
    ):
        shutil.copyfile(_SCRIPTS / relative, scripts / relative)
    (workspace / "pyproject.toml").write_text(
        "[tool.uv.sources]\n"
        f'imbue-mngr = {{ git = "https://github.com/imbue-ai/mngr", rev = "{rev}", '
        'subdirectory = "libs/mngr" }\n',
        encoding="utf-8",
    )
    return workspace, rev


def _run_script(
    root: Path, workspace: Path, global_config: str
) -> subprocess.CompletedProcess[str]:
    """Run the script with a global git config of ``global_config``, and a system config that
    sends ``https://github.com`` to the mirror. The system rewrite is one character shorter
    than the gateway's ``https://github.com/``, and git takes the longest match: the gateway
    wins while the global config has it, and the mirror answers once it is left out."""
    system_gitconfig = root / "system-gitconfig"
    system_gitconfig.write_text(
        f'[url "{(root / "gh").as_uri()}"]\n\tinsteadOf = https://github.com\n',
        encoding="utf-8",
    )
    global_gitconfig = root / "global-gitconfig"
    global_gitconfig.write_text(global_config, encoding="utf-8")
    return subprocess.run(
        ["bash", str(workspace / "system" / "scripts" / "fetch_mngr_assets.sh")],
        cwd=workspace,
        env={
            **os.environ,
            "GIT_CONFIG_SYSTEM": str(system_gitconfig),
            "GIT_CONFIG_GLOBAL": str(global_gitconfig),
            "GIT_TERMINAL_PROMPT": "0",
            "MNGR_INTERNAL_GIT_TOKEN_FILE": str(root / "no-such-token"),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_fetch_the_gateway_refuses_runs_again_without_it(tmp_path: Path) -> None:
    workspace, rev = _workspace_pinning_a_mirror(tmp_path)

    result = _run_script(
        tmp_path,
        workspace,
        f'[url "{_DEAD_GATEWAY}/gateway/https://github.com/"]\n'
        "\tinsteadOf = https://github.com/\n",
    )

    assert result.returncode == 0, result.stderr
    assert "the latchkey gateway refused the mngr asset fetch" in result.stderr
    assets = workspace / "system" / "vendor" / "mngr-assets"
    assert (assets / "style_guide.md").read_text() == "# style\n"
    assert (assets / ".commit").read_text().startswith(f"{rev} ")


def test_a_fetch_failing_for_another_reason_is_not_run_again(tmp_path: Path) -> None:
    workspace, _ = _workspace_pinning_a_mirror(tmp_path)
    # A rewrite of the user's own sends the pin nowhere; no gateway is configured.
    result = _run_script(
        tmp_path,
        workspace,
        f'[url "{(tmp_path / "nowhere").as_uri()}/"]\n\tinsteadOf = https://github.com/\n',
    )

    assert result.returncode == 1
    assert "nowhere" in result.stderr
    assert "gateway" not in result.stderr
    assert not (workspace / "system" / "vendor" / "mngr-assets").exists()
