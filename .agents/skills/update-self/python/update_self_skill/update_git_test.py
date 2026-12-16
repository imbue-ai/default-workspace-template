"""Tests for running a GitHub fetch again without a latchkey gateway that refused it."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from update_self_skill import (
    update_environment,
    update_git,
    update_self,
    user_package_migration,
)
from update_self_skill.git_gateway_testing import (
    RefusingGitGateway,
    write_gateway_gitconfig,
)
from update_self_skill.update_banding import keep_protected
from update_self_skill.update_runtime import ApplyFailed, Runner

_TEMPLATE_URL = "https://github.com/imbue-ai/default-workspace-template.git"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def _refusal(gateway_url: str) -> str:
    return (
        f"fatal: could not read Username for '{gateway_url}': terminal prompts disabled"
    )


def _global_entries(gitconfig: Path) -> list[str]:
    return _git(
        gitconfig.parent, "config", "--file", str(gitconfig), "--list"
    ).splitlines()


def test_env_without_gateway_leaves_out_only_the_gateway_entries(
    tmp_path: Path,
) -> None:
    gateway_url = "http://127.0.0.1:1989"
    gitconfig = tmp_path / "gitconfig"
    write_gateway_gitconfig(gitconfig, gateway_url)
    original = gitconfig.read_text()

    with update_git.env_without_gateway(
        _refusal(gateway_url), {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)}
    ) as direct_env:
        assert direct_env is not None
        copy = Path(direct_env["GIT_CONFIG_GLOBAL"])
        assert sorted(_global_entries(copy)) == [
            "core.hookspath=/home/user/workspace/system/libs/github_sync/git_hooks",
            "safe.directory=/home/user/workspace",
            "url.https://github.com/.insteadof=git@github.com:",
            "user.email=test@example.com",
            "user.name=Test User",
        ]

    assert not copy.exists()
    assert gitconfig.read_text() == original


def test_env_without_gateway_is_none_for_a_failure_the_gateway_did_not_cause(
    tmp_path: Path,
) -> None:
    gitconfig = tmp_path / "gitconfig"
    write_gateway_gitconfig(gitconfig, "http://127.0.0.1:1989")

    with update_git.env_without_gateway(
        "error: No space left on device",
        {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)},
    ) as direct_env:
        assert direct_env is None


def test_env_without_gateway_is_none_without_a_gateway(tmp_path: Path) -> None:
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\n\tname = Plain\n", encoding="utf-8")

    with update_git.env_without_gateway(
        _refusal("http://127.0.0.1:1989"),
        {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig)},
    ) as direct_env:
        assert direct_env is None


def _template_mirror(root: Path) -> Path:
    """A bare repository standing in for the public template, holding ``minds-v0.1.0``, and
    the directory to rewrite ``https://github.com`` to so that the template URL reaches it."""
    mirror_root = root / "gh"
    upstream = mirror_root / "imbue-ai" / "default-workspace-template.git"
    upstream.mkdir(parents=True)
    _git(root, "init", "--bare", "-q", "-b", "main", str(upstream))
    seed = root / "seed"
    _git(root, "clone", "-q", str(upstream), str(seed))
    _git(
        seed,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@e",
        "commit",
        "--allow-empty",
        "-q",
        "-m",
        "v1",
    )
    _git(seed, "tag", "minds-v0.1.0")
    _git(seed, "push", "-q", "origin", "main", "--tags")
    return mirror_root


def _workspace(root: Path, mirror_root: Path) -> Path:
    """A workspace with no ``upstream`` remote yet, whose own config sends the template URL
    to ``mirror_root``.

    That rewrite matches ``https://github.com``, one character shorter than the gateway's
    ``https://github.com/``, and git takes the longest match: the gateway wins while the
    global config has it, and the mirror answers once it is left out.
    """
    workspace = root / "workspace"
    _git(root, "init", "-q", "-b", "main", str(workspace))
    (workspace / "system" / "config").mkdir(parents=True)
    (workspace / "system" / "config" / "parent.toml").write_text(
        f'url = "{_TEMPLATE_URL}"\n', encoding="utf-8"
    )
    _git(
        workspace,
        "config",
        f"url.{mirror_root.as_uri()}.insteadOf",
        "https://github.com",
    )
    return workspace


def test_fetch_upstream_fetches_past_a_refusing_gateway(
    tmp_path: Path,
    refusing_git_gateway: RefusingGitGateway,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = _workspace(tmp_path, _template_mirror(tmp_path))

    assert update_self.main(["fetch-upstream", "--repo-root", str(workspace)]) == 0

    assert _git(workspace, "config", "remote.upstream.url") == _TEMPLATE_URL
    assert _git(workspace, "tag", "--list", "minds-v*") == "minds-v0.1.0"
    err = capsys.readouterr().err
    assert "the latchkey gateway refused `git fetch upstream --tags --force`" in err
    assert "reconnect GitHub" in err


def test_fetch_upstream_names_the_github_connection_when_the_retry_fails_too(
    tmp_path: Path,
    refusing_git_gateway: RefusingGitGateway,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = _workspace(tmp_path, tmp_path / "no-such-mirror")

    assert update_self.main(["fetch-upstream", "--repo-root", str(workspace)]) == 1

    err = capsys.readouterr().err
    assert err.startswith(
        "error: `git fetch upstream --tags --force` failed at the latchkey gateway, "
        "and again without it."
    )
    assert "reconnect GitHub" in err
    assert "no-such-mirror" in err


def test_fetch_upstream_reports_a_failure_the_gateway_did_not_cause(
    tmp_path: Path,
    refusing_git_gateway: RefusingGitGateway,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = _workspace(tmp_path, tmp_path / "no-such-mirror")
    _git(workspace, "remote", "add", "upstream", (tmp_path / "no-such-repo").as_uri())

    assert update_self.main(["fetch-upstream", "--repo-root", str(workspace)]) == 1

    err = capsys.readouterr().err
    assert err.startswith("error: `git fetch upstream --tags --force` failed: ")
    assert "no-such-repo" in err
    assert "gateway" not in err


def test_fetch_upstream_completes_a_shallow_clone(tmp_path: Path) -> None:
    mirror_root = _template_mirror(tmp_path)
    upstream = mirror_root / "imbue-ai" / "default-workspace-template.git"
    seed = tmp_path / "seed"
    _git(
        seed,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@e",
        "commit",
        "--allow-empty",
        "-q",
        "-m",
        "v2",
    )
    _git(seed, "push", "-q", "origin", "main")
    workspace = tmp_path / "shallow"
    _git(
        tmp_path,
        "clone",
        "-q",
        "--depth",
        "1",
        "--origin",
        "upstream",
        upstream.as_uri(),
        str(workspace),
    )
    assert (workspace / ".git" / "shallow").is_file()

    update_git.fetch_upstream(workspace)

    assert not (workspace / ".git" / "shallow").exists()
    assert _git(workspace, "rev-list", "--count", "HEAD") == "2"


def test_step_2_stops_on_a_failed_fetch_before_resolving_the_target(
    tmp_path: Path,
) -> None:
    skill_dir = Path(__file__).resolve().parents[2]
    skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    step_2 = skill_text[
        skill_text.index("## 2. Resolve the target") : skill_text.index(
            "## 3. Dispatch the worker"
        )
    ]
    [block] = [
        b
        for b in re.findall(r"```bash\n(.*?)```", step_2, re.DOTALL)
        if "resolve-target" in b
    ]
    target_json = tmp_path / "target.json"
    block = block.replace("/tmp/update-self-target.json", str(target_json))

    workspace = tmp_path / "workspace"
    _git(tmp_path, "init", "-q", "-b", "main", str(workspace))
    _git(workspace, "remote", "add", "upstream", (tmp_path / "no-such-repo").as_uri())
    for part in ("scripts", "python"):
        shutil.copytree(
            skill_dir / part,
            workspace / update_self.SKILL_DIR_REL / part,
            ignore=shutil.ignore_patterns("__pycache__", ".venv"),
        )

    result = subprocess.run(
        ["bash", "-c", block],
        cwd=workspace,
        env={
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stderr.startswith(
        "error: `git fetch upstream --tags --force` failed: "
    )
    assert not target_json.exists()


class _RefusedThroughGatewayRunner(Runner):
    """Fails each command the way uv fails a fetch the gateway refuses, unless the global
    git config it runs under leaves the gateway out; records that config's entries."""

    def __init__(
        self, gateway_url: str, *, fails_without_gateway: bool = False
    ) -> None:
        self.gateway_url = gateway_url
        self.fails_without_gateway = fails_without_gateway
        self.configs_seen: list[str] = []

    def run(self, argv, **kwargs) -> subprocess.CompletedProcess:
        gitconfig = (kwargs.get("env") or os.environ)["GIT_CONFIG_GLOBAL"]
        text = Path(gitconfig).read_text(encoding="utf-8")
        self.configs_seen.append(text)
        if self.gateway_url in text:
            return subprocess.CompletedProcess(
                list(argv), 128, "", _refusal(self.gateway_url)
            )
        if self.fails_without_gateway:
            return subprocess.CompletedProcess(
                list(argv), 128, "", "fatal: repository not found"
            )
        return subprocess.CompletedProcess(list(argv), 0, "", "")


def _assets_script(repo_root: Path) -> None:
    script = repo_root / "system" / "scripts" / "fetch_mngr_assets.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")


def test_an_apply_step_the_gateway_refuses_runs_again_without_it(
    tmp_path: Path,
    refusing_git_gateway: RefusingGitGateway,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo_root = tmp_path / "repo"
    _assets_script(repo_root)
    runner = _RefusedThroughGatewayRunner(refusing_git_gateway.url)

    update_environment._fetch_mngr_assets(repo_root, runner, keep_protected)

    assert len(runner.configs_seen) == 2
    assert "/gateway/" in runner.configs_seen[0]
    assert "/gateway/" not in runner.configs_seen[1]
    assert "directory = /home/user/workspace" in runner.configs_seen[1]
    assert "the latchkey gateway refused" in capsys.readouterr().err


def test_an_apply_step_failing_without_the_gateway_too_names_the_github_connection(
    tmp_path: Path, refusing_git_gateway: RefusingGitGateway
) -> None:
    repo_root = tmp_path / "repo"
    _assets_script(repo_root)
    runner = _RefusedThroughGatewayRunner(
        refusing_git_gateway.url, fails_without_gateway=True
    )

    with pytest.raises(ApplyFailed) as raised:
        update_environment._fetch_mngr_assets(repo_root, runner, keep_protected)

    message = str(raised.value)
    assert "failed at the latchkey gateway, and again without it" in message
    assert "reconnect GitHub" in message
    assert "repository not found" in message


def test_an_apply_step_failing_for_another_reason_is_not_run_again(
    tmp_path: Path, refusing_git_gateway: RefusingGitGateway
) -> None:
    repo_root = tmp_path / "repo"
    _assets_script(repo_root)
    calls: list[list[str]] = []

    class _FailingRunner(Runner):
        def run(self, argv, **kwargs) -> subprocess.CompletedProcess:
            calls.append(list(argv))
            return subprocess.CompletedProcess(list(argv), 1, "", "error: disk full")

    with pytest.raises(ApplyFailed, match="disk full"):
        update_environment._fetch_mngr_assets(
            repo_root, _FailingRunner(), keep_protected
        )

    assert len(calls) == 1


def test_a_relock_the_gateway_refuses_runs_again_without_it(
    tmp_path: Path,
    refusing_git_gateway: RefusingGitGateway,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Fails as uv does under the gateway, and succeeds once the global config leaves it out.
    command = [
        "bash",
        "-c",
        f'if grep -q /gateway/ "$GIT_CONFIG_GLOBAL"; then echo "{_refusal(refusing_git_gateway.url)}" >&2; exit 1; fi; echo locked',
    ]

    result = user_package_migration.run_subprocess(command, tmp_path)

    assert result == user_package_migration.Completed(0, "locked\n", "")
    assert "the latchkey gateway refused" in capsys.readouterr().err
