"""Git fetch helpers that fall back past a broken latchkey gateway rewrite for public upstreams.

When GitHub sync is enabled, global git config rewrites every ``https://github.com/`` URL
through the workspace's latchkey gateway (``url.<gateway>/gateway/https://github.com/.insteadOf``
plus ``X-Latchkey-Gateway-*`` headers). If the user's GitHub credential in latchkey is invalid or
expired, that rewrite breaks fetches from public repositories (the template upstream, the public
``mngr`` pin). Removing only the gateway sections in a temporary copy of the global config lets
public fetches succeed while preserving ``safe.directory``, ``user.*``, ``core.hooksPath``, and
non-gateway URL rewrites.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Iterator, Mapping, Sequence

_GITHUB_URL_PREFIX = "https://github.com/"
_GATEWAY_HEADER_PREFIXES = (
    "X-Latchkey-Gateway-Password",
    "X-Latchkey-Gateway-Permissions-Override",
)
_PARENT_TOML_REL = Path("system/config/parent.toml")


class UpstreamFetchError(Exception):
    """Raised when fetching from the template upstream remote fails."""


def _merged_env(base_env: Mapping[str, str] | None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _gateway_config_origin(env: Mapping[str, str]) -> Path | None:
    """Path of the global git config file that rewrites ``https://github.com/`` through a
    latchkey gateway, or ``None`` when no such rewrite is active."""
    result = subprocess.run(
        [
            "git",
            "config",
            "--global",
            "--show-origin",
            "--get-regexp",
            r"^url\..*\.insteadof$",
        ],
        cwd=tempfile.gettempdir(),
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        origin, sep, rest = line.partition("\t")
        if not sep or not origin.startswith("file:"):
            continue
        key, _, value = rest.partition(" ")
        if value == _GITHUB_URL_PREFIX and "/gateway/" in key.lower():
            return Path(origin.removeprefix("file:"))
    return None


def _strip_gateway_entries(config_path: Path, env: Mapping[str, str]) -> None:
    """Unset latchkey gateway ``insteadOf`` and ``extraHeader`` entries in ``config_path``."""
    insteadof = subprocess.run(
        ["git", "config", "--file", str(config_path), "--get-regexp", r"^url\..*\.insteadof$"],
        cwd=tempfile.gettempdir(),
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if insteadof.returncode == 0:
        for line in insteadof.stdout.splitlines():
            key, _, value = line.partition(" ")
            if value == _GITHUB_URL_PREFIX and "/gateway/" in key.lower():
                subprocess.run(
                    ["git", "config", "--file", str(config_path), "--unset-all", key],
                    cwd=tempfile.gettempdir(),
                    env=dict(env),
                    capture_output=True,
                    text=True,
                    check=False,
                )

    headers = subprocess.run(
        ["git", "config", "--file", str(config_path), "--get-regexp", r"^http\..*\.extraheader$"],
        cwd=tempfile.gettempdir(),
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if headers.returncode == 0:
        seen_keys: set[str] = set()
        for line in headers.stdout.splitlines():
            key, _, value = line.partition(" ")
            if key and key not in seen_keys and value.startswith(_GATEWAY_HEADER_PREFIXES):
                seen_keys.add(key)
                subprocess.run(
                    ["git", "config", "--file", str(config_path), "--unset-all", key],
                    cwd=tempfile.gettempdir(),
                    env=dict(env),
                    capture_output=True,
                    text=True,
                    check=False,
                )


@contextlib.contextmanager
def without_gateway_git_config(
    base_env: Mapping[str, str] | None = None,
) -> Iterator[dict[str, str] | None]:
    """Yield an environment whose ``GIT_CONFIG_GLOBAL`` is a temporary copy of the global git
    config with latchkey gateway sections removed, or ``None`` when no gateway rewrite is active.

    Non-gateway settings (``safe.directory``, ``user.*``, ``core.hooksPath``, SSH-to-HTTPS
    rewrites) are preserved.
    """
    env = _merged_env(base_env)
    origin = _gateway_config_origin(env)
    if origin is None or not origin.is_file():
        yield None
        return
    with tempfile.NamedTemporaryFile(
        prefix="update-self-gitconfig-", delete=False
    ) as tmp:
        sanitized_path = Path(tmp.name)
    try:
        shutil.copyfile(origin, sanitized_path)
        _strip_gateway_entries(sanitized_path, env)
        sanitized_env = dict(env)
        sanitized_env["GIT_CONFIG_GLOBAL"] = str(sanitized_path)
        yield sanitized_env
    finally:
        sanitized_path.unlink(missing_ok=True)


def run_git_with_public_fallback(
    args: Sequence[str],
    repo_root: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Run ``git <args>`` in ``repo_root``; on failure while a latchkey gateway rewrite is active,
    retry once without the gateway sections so public repositories still fetch.

    Returns stdout (stripped). Raises :class:`UpstreamFetchError` when the command fails.
    """
    effective_env = _merged_env(env)
    first = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        env=effective_env,
        capture_output=True,
        text=True,
        check=False,
    )
    if first.returncode == 0:
        return first.stdout.strip()
    first_detail = (first.stderr or first.stdout).strip() or f"exit {first.returncode}"

    with without_gateway_git_config(effective_env) as direct_env:
        if direct_env is None:
            raise UpstreamFetchError(
                f"`git {' '.join(args)}` failed: {first_detail}"
            )
        second = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            env=direct_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if second.returncode == 0:
            sys.stderr.write(
                f"note: `git {' '.join(args)}` failed through the latchkey gateway "
                f"({first_detail.splitlines()[0]}); succeeded directly.\n"
            )
            return second.stdout.strip()
        second_detail = (
            (second.stderr or second.stdout).strip() or f"exit {second.returncode}"
        )
        raise UpstreamFetchError(
            f"`git {' '.join(args)}` failed through the latchkey gateway ({first_detail}) "
            f"and directly ({second_detail})"
        )


def _ensure_upstream_remote(
    repo_root: Path, remote: str, env: Mapping[str, str]
) -> None:
    """Ensure ``remote`` is configured in ``repo_root``, adding it from ``parent.toml`` if absent."""
    existing = subprocess.run(
        ["git", "config", "--get", f"remote.{remote}.url"],
        cwd=repo_root,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if existing.returncode == 0 and existing.stdout.strip():
        return
    parent_toml = repo_root / _PARENT_TOML_REL
    try:
        url = tomllib.loads(parent_toml.read_text(encoding="utf-8")).get("url")
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise UpstreamFetchError(
            f"remote {remote!r} is not configured and {_PARENT_TOML_REL} could not be read: {exc}"
        ) from exc
    if not isinstance(url, str) or not url.strip():
        raise UpstreamFetchError(
            f"remote {remote!r} is not configured and {_PARENT_TOML_REL} names no url"
        )
    add = subprocess.run(
        ["git", "remote", "add", remote, url.strip()],
        cwd=repo_root,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )
    if add.returncode != 0:
        detail = (add.stderr or add.stdout).strip() or f"exit {add.returncode}"
        raise UpstreamFetchError(f"could not add remote {remote!r}: {detail}")


def fetch_upstream(
    repo_root: Path,
    *,
    remote: str = "upstream",
    unshallow: bool = True,
    env: Mapping[str, str] | None = None,
) -> None:
    """Ensure ``remote`` exists, unshallow a shallow clone if requested, and fetch tags forced."""
    effective_env = _merged_env(env)
    _ensure_upstream_remote(repo_root, remote, effective_env)
    if unshallow:
        common_dir_result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=repo_root,
            env=effective_env,
            capture_output=True,
            text=True,
            check=False,
        )
        if common_dir_result.returncode == 0:
            common_dir = Path(common_dir_result.stdout.strip())
            if not common_dir.is_absolute():
                common_dir = repo_root / common_dir
            if (common_dir / "shallow").is_file():
                run_git_with_public_fallback(
                    ["fetch", "--unshallow", remote], repo_root, env=effective_env
                )
    run_git_with_public_fallback(
        ["fetch", remote, "--tags", "--force"], repo_root, env=effective_env
    )
