"""Tests for system/scripts/fetch_mngr_assets.sh gateway fallback."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "system" / "scripts" / "fetch_mngr_assets.sh"


def _git_in(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_fetch_mngr_assets_falls_back_directly_when_gateway_rewrite_fails(
    tmp_path: Path,
) -> None:
    # Build a fake mngr repository containing every path fetch_mngr_assets.sh expects.
    mirror_root = tmp_path / "gh" / "imbue-ai"
    mirror_root.mkdir(parents=True)
    mngr_repo = mirror_root / "mngr"
    _git_in(tmp_path, "init", "--bare", "-q", "-b", "main", str(mngr_repo))

    seed = tmp_path / "seed"
    _git_in(tmp_path, "clone", "-q", str(mngr_repo), str(seed))
    for rel_path, content in [
        ("apps/minds/imbue/minds/desktop_client/static/embed.js", "// embed\n"),
        ("apps/minds/electron/link-externality-vectors.json", "[]\n"),
        ("style_guide.md", "# style\n"),
        ("skill_authoring_guide.md", "# skills\n"),
        ("apps/minds/imbue/minds/desktop_client/workspace_profile_contract.json", "{}\n"),
    ]:
        target = seed / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git_in(seed, "add", ".")
    _git_in(seed, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "assets")
    rev = _git_in(seed, "rev-parse", "HEAD")
    _git_in(seed, "push", "-q", "origin", "main")

    # Stage a minimal repo tree containing the real scripts and a pyproject pin pointing at
    # https://github.com/imbue-ai/mngr.git (rewritten via GIT_CONFIG_SYSTEM to the local bare
    # mirror when GIT_CONFIG_GLOBAL=/dev/null removes the broken gateway rewrite).
    fake_root = tmp_path / "workspace"
    scripts_dir = fake_root / "system" / "scripts"
    bare_dir = scripts_dir / "workspace_bare_scripts"
    bare_dir.mkdir(parents=True)
    for src, dst in [
        (_SCRIPT, scripts_dir / "fetch_mngr_assets.sh"),
        (_REPO_ROOT / "system" / "scripts" / "_mngr_git_auth.sh", scripts_dir / "_mngr_git_auth.sh"),
        (
            _REPO_ROOT / "system" / "scripts" / "workspace_bare_scripts" / "list_mngr_plugins.py",
            bare_dir / "list_mngr_plugins.py",
        ),
    ]:
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    (fake_root / "pyproject.toml").write_text(
        "[tool.uv.sources]\n"
        f'imbue-mngr = {{ git = "https://github.com/imbue-ai/mngr", rev = "{rev}", subdirectory = "libs/mngr" }}\n',
        encoding="utf-8",
    )

    # System config rewrites `https://github.com` (18 chars) to the local bare mirror;
    # global config rewrites `https://github.com/` (19 chars) to a dead latchkey gateway.
    system_gitconfig = tmp_path / "system-gitconfig"
    system_gitconfig.write_text(
        f'[url "{(tmp_path / "gh").as_uri()}"]\n'
        "\tinsteadOf = https://github.com\n",
        encoding="utf-8",
    )
    global_gitconfig = tmp_path / "global-gitconfig"
    global_gitconfig.write_text(
        '[url "http://127.0.0.1:1/gateway/https://github.com/"]\n'
        "\tinsteadOf = https://github.com/\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        ["bash", str(scripts_dir / "fetch_mngr_assets.sh")],
        cwd=fake_root,
        env={
            **os.environ,
            "GIT_CONFIG_SYSTEM": str(system_gitconfig),
            "GIT_CONFIG_GLOBAL": str(global_gitconfig),
            "GIT_TERMINAL_PROMPT": "0",
            "MNGR_INTERNAL_GIT_TOKEN_FILE": str(tmp_path / "no-such-token"),
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "retrying directly" in result.stderr
    assert (fake_root / "system" / "vendor" / "mngr-assets" / "style_guide.md").read_text() == "# style\n"
    assert (fake_root / "system" / "vendor" / "mngr-assets" / ".commit").read_text().startswith(f"{rev} ")
