"""Tests for public-upstream git fallback past broken latchkey gateway rewrites."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from update_self_skill import update_environment, update_git, update_self, update_target
from update_self_skill.update_banding import keep_protected
from update_self_skill.update_runtime import ApplyFailed, Runner


def _git_in(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=merged_env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _write_gateway_gitconfig(path: Path) -> None:
    path.write_text(
        "[safe]\n"
        "\tdirectory = /home/user/workspace\n"
        "[user]\n"
        "\tname = Test User\n"
        "\temail = test@example.com\n"
        '[url "https://github.com/"]\n'
        "\tinsteadOf = git@github.com:\n"
        "\tinsteadOf = ssh://git@github.com/\n"
        '[url "http://127.0.0.1:1/gateway/https://github.com/"]\n'
        "\tinsteadOf = https://github.com/\n"
        '[http "http://127.0.0.1:1/"]\n'
        "\textraHeader = X-Latchkey-Gateway-Password: secret\n"
        "\textraHeader = X-Latchkey-Gateway-Permissions-Override: jwt\n"
        "[core]\n"
        "\thooksPath = /home/user/workspace/system/libs/github_sync/git_hooks\n",
        encoding="utf-8",
    )


def test_without_gateway_git_config_strips_only_gateway_entries(tmp_path: Path) -> None:
    gitconfig = tmp_path / ".gitconfig"
    _write_gateway_gitconfig(gitconfig)
    base_env = {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)}

    with update_git.without_gateway_git_config(base_env) as sanitized_env:
        assert sanitized_env is not None
        sanitized_path = Path(sanitized_env["GIT_CONFIG_GLOBAL"])
        assert sanitized_path != gitconfig
        assert sanitized_path.is_file()
        assert sanitized_env["GIT_TERMINAL_PROMPT"] == "0"

        listed = subprocess.run(
            ["git", "config", "--file", str(sanitized_path), "--list"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "/gateway/" not in listed
        assert "X-Latchkey-Gateway-" not in listed
        assert "safe.directory=/home/user/workspace" in listed
        assert "user.name=Test User" in listed
        assert "core.hookspath=/home/user/workspace/system/libs/github_sync/git_hooks" in listed
        assert "url.https://github.com/.insteadof=git@github.com:" in listed
        assert "url.https://github.com/.insteadof=ssh://git@github.com/" in listed

    assert not sanitized_path.exists()


def test_without_gateway_git_config_returns_none_without_gateway_rewrite(
    tmp_path: Path,
) -> None:
    gitconfig = tmp_path / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = Plain\n", encoding="utf-8")
    base_env = {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)}

    with update_git.without_gateway_git_config(base_env) as sanitized_env:
        assert sanitized_env is None


def test_fetch_upstream_falls_back_directly_when_gateway_rewrite_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Local bare mirror of https://github.com/imbue-ai/default-workspace-template.git.
    # The repo-local rewrite matches `https://github.com` (18 chars), while the broken
    # global gateway rewrite matches `https://github.com/` (19 chars). Git applies the
    # longest prefix, so the first attempt routes through the dead gateway and fails,
    # and the fallback without the global gateway sections routes to the local bare repo.
    mirror_root = tmp_path / "gh" / "imbue-ai"
    mirror_root.mkdir(parents=True)
    upstream = mirror_root / "default-workspace-template.git"
    _git_in(tmp_path, "init", "--bare", "-q", "-b", "main", str(upstream))

    seed = tmp_path / "seed"
    _git_in(tmp_path, "clone", "-q", str(upstream), str(seed))
    _git_in(seed, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "--allow-empty", "-q", "-m", "v1")
    _git_in(seed, "tag", "minds-v0.1.0")
    _git_in(seed, "push", "-q", "origin", "main", "--tags")

    workspace = tmp_path / "workspace"
    _git_in(tmp_path, "clone", "-q", "--no-tags", str(upstream), str(workspace))
    _git_in(workspace, "remote", "remove", "origin")
    (workspace / "system" / "config").mkdir(parents=True)
    (workspace / "system" / "config" / "parent.toml").write_text(
        'url = "https://github.com/imbue-ai/default-workspace-template.git"\n',
        encoding="utf-8",
    )
    _git_in(
        workspace,
        "config",
        f"url.{(tmp_path / 'gh').as_uri()}.insteadOf",
        "https://github.com",
    )

    gitconfig = tmp_path / ".gitconfig"
    _write_gateway_gitconfig(gitconfig)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)}

    update_git.fetch_upstream(workspace, env=env)

    tags = _git_in(workspace, "tag", "--list", "minds-v*")
    assert tags == "minds-v0.1.0"
    assert "succeeded directly" in capsys.readouterr().err


def test_fetch_upstream_fails_cleanly_when_upstream_is_unreachable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    _git_in(tmp_path, "init", "-q", "-b", "main", str(workspace))
    _git_in(workspace, "remote", "add", "upstream", "http://127.0.0.1:1/nonexistent.git")

    gitconfig = tmp_path / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = Plain\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))

    exit_code = update_self.main(["fetch-upstream", "--repo-root", str(workspace)])

    assert exit_code == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "Something is wrong with that release" not in err


def test_step_2_stops_on_fetch_failure_before_resolve_target(
    tmp_path: Path,
) -> None:
    """When fetching upstream fails, Step 2 exits on fetch-upstream instead of falling through
    to resolve-target and reporting the release tag as missing upstream."""
    skill_dir = Path(__file__).resolve().parents[2]
    skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    step_2_start = skill_text.index("## 2. Resolve the target")
    step_2_end = skill_text.index("## 3. Dispatch the worker")
    blocks = re.findall(r"```bash\n(.*?)```", skill_text[step_2_start:step_2_end], re.DOTALL)
    [block] = [b for b in blocks if "resolve-target" in b]
    block = block.replace('PINNED_CEILING=""', 'PINNED_CEILING="minds-v0.99.0"')
    block = block.replace("/tmp/update-self-target.json", str(tmp_path / "target.json"))

    workspace = tmp_path / "workspace"
    _git_in(tmp_path, "init", "-q", "-b", "main", str(workspace))
    _git_in(workspace, "remote", "add", "upstream", "http://127.0.0.1:1/nonexistent.git")
    for part in ("scripts", "python"):
        shutil.copytree(
            skill_dir / part,
            workspace / update_self.SKILL_DIR_REL / part,
            ignore=shutil.ignore_patterns("__pycache__", ".venv"),
        )

    gitconfig = tmp_path / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = Plain\n", encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}",
        "GIT_CONFIG_GLOBAL": str(gitconfig),
        "GIT_TERMINAL_PROMPT": "0",
    }
    result = subprocess.run(
        ["bash", "-c", block],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "failed:" in result.stderr
    assert "Something is wrong with that release" not in result.stderr
    assert not (tmp_path / "target.json").exists()


def test_resolve_target_local_tags_missing_ceiling_notes_fetch_or_release() -> None:
    with pytest.raises(update_target.CeilingNotReleasedError) as exc_info:
        update_target.resolve_target(
            None, ["minds-v0.11.3"], ceiling="minds-v0.11.5", is_local_tags=True
        )
    message = str(exc_info.value)
    assert "minds-v0.11.5" in message
    assert "no such tag" in message
    assert "fetch" in message


def test_environment_step_retries_without_gateway_gitconfig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gitconfig = tmp_path / ".gitconfig"
    _write_gateway_gitconfig(gitconfig)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))

    seen_configs: list[str | None] = []

    class _GatewayFailingRunner(Runner):
        def run(self, argv, **kwargs):
            env = kwargs.get("env") or os.environ
            cfg = env.get("GIT_CONFIG_GLOBAL")
            seen_configs.append(cfg)
            if cfg == str(gitconfig):
                return subprocess.CompletedProcess(
                    list(argv),
                    128,
                    "",
                    "fatal: could not read Username for 'http://127.0.0.1:1': No such device or address",
                )
            assert cfg is not None
            text = Path(cfg).read_text(encoding="utf-8")
            assert "/gateway/" not in text
            return subprocess.CompletedProcess(list(argv), 0, "ok", "")

    script = tmp_path / "system" / "scripts" / "fetch_mngr_assets.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

    update_environment._fetch_mngr_assets(tmp_path, _GatewayFailingRunner(), keep_protected)

    assert len(seen_configs) == 2
    assert seen_configs[0] == str(gitconfig)
    assert seen_configs[1] != str(gitconfig)


def test_environment_step_does_not_retry_without_gateway_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gitconfig = tmp_path / ".gitconfig"
    gitconfig.write_text("[user]\n\tname = Plain\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))

    calls = 0

    class _FailingRunner(Runner):
        def run(self, argv, **kwargs):
            nonlocal calls
            calls += 1
            return subprocess.CompletedProcess(list(argv), 1, "", "boom")

    script = tmp_path / "system" / "scripts" / "fetch_mngr_assets.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")

    with pytest.raises(ApplyFailed):
        update_environment._fetch_mngr_assets(tmp_path, _FailingRunner(), keep_protected)

    assert calls == 1
