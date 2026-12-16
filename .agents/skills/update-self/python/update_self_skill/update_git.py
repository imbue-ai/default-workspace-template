"""Running a GitHub fetch again without the latchkey gateway, when the gateway refused it.

With GitHub sync on, the global git config sends every ``https://github.com/`` URL through
this workspace's latchkey gateway: an ``insteadOf`` rewrite to
``<gateway>/gateway/https://github.com/`` plus ``X-Latchkey-Gateway-*`` headers
(``github_sync.wiring`` writes them). When the GitHub connection behind the gateway has
expired or been revoked, the gateway refuses every GitHub fetch, public repositories
included: the template upstream, and the public mngr pin that uv, ``fetch_mngr_assets.sh``
and a user package's relock fetch. A public repository needs no credential, so a command
whose failure names the gateway runs once more with ``GIT_CONFIG_GLOBAL`` pointed at a copy
of the global config that leaves out only the gateway's entries. A private repository fails
that second run too, and the error then says to reconnect GitHub.

Standard library only: the bare tier runs this.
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
from typing import Generator, Mapping, Sequence

_GITHUB_URL_PREFIX = "https://github.com/"
_GATEWAY_PATH = "/gateway/"
_GATEWAY_HEADER_PREFIXES = (
    "X-Latchkey-Gateway-Password",
    "X-Latchkey-Gateway-Permissions-Override",
)

RECONNECT_GITHUB = (
    "A GitHub connection that has expired or been revoked makes this workspace's latchkey "
    "gateway refuse every GitHub fetch: reconnect GitHub in the Permissions tab of this "
    "workspace's options in Imbue Studio."
)


class UpstreamFetchError(Exception):
    """Fetching from the template upstream failed; the message says why."""


def _git_config(
    args: Sequence[str], env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "config", *args],
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
    )


def _gateway_rewrite(env: Mapping[str, str]) -> tuple[Path, str] | None:
    """The global config file that rewrites ``https://github.com/`` through a latchkey
    gateway, and that gateway's URL; None when no such rewrite is configured."""
    listed = _git_config(
        ["--global", "--show-origin", "--get-regexp", r"^url\..*\.insteadof$"], env
    )
    for line in listed.stdout.splitlines():
        origin, _, entry = line.partition("\t")
        key, _, value = entry.partition(" ")
        rewritten_to = key.removeprefix("url.").removesuffix(".insteadof")
        gateway, is_gateway, target = rewritten_to.partition(_GATEWAY_PATH)
        if (
            origin.startswith("file:")
            and value == _GITHUB_URL_PREFIX
            and is_gateway
            and target == _GITHUB_URL_PREFIX
        ):
            return Path(origin.removeprefix("file:")), gateway
    return None


def _remove_gateway_entries(config: Path, env: Mapping[str, str]) -> None:
    """Unset, in ``config``, the gateway's rewrite and header entries, as
    ``github_sync.wiring`` recognizes them; every other entry stays."""
    listed = _git_config(
        [
            "--file",
            str(config),
            "--get-regexp",
            r"^(url\..*\.insteadof|http\..*\.extraheader)$",
        ],
        env,
    )
    gateway_keys: set[str] = set()
    for line in listed.stdout.splitlines():
        key, _, value = line.partition(" ")
        is_rewrite = (
            key.startswith("url.")
            and _GATEWAY_PATH in key
            and value == _GITHUB_URL_PREFIX
        )
        is_header = key.startswith("http.") and value.startswith(
            _GATEWAY_HEADER_PREFIXES
        )
        if is_rewrite or is_header:
            gateway_keys.add(key)
    for key in sorted(gateway_keys):
        _git_config(["--file", str(config), "--unset-all", key], env)


@contextlib.contextmanager
def env_without_gateway(
    failure: str, env: Mapping[str, str] | None = None
) -> Generator[dict[str, str] | None, None, None]:
    """``env`` (this process's when None) with ``GIT_CONFIG_GLOBAL`` naming a copy of the
    global git config without the latchkey gateway's entries, for the length of the block.

    None when the global config routes GitHub through no gateway, or when ``failure`` -- the
    output of the command that failed -- does not name the gateway's URL: that failure was
    not the gateway's, and a second run without it would only hide the first error.
    """
    base = dict(os.environ if env is None else env)
    rewrite = _gateway_rewrite(base)
    if rewrite is None or rewrite[1] not in failure:
        yield None
        return
    config, _ = rewrite
    handle, name = tempfile.mkstemp(prefix="gitconfig-without-gateway-")
    os.close(handle)
    copy = Path(name)
    try:
        shutil.copyfile(config, copy)
        _remove_gateway_entries(copy, base)
        yield {**base, "GIT_CONFIG_GLOBAL": str(copy), "GIT_TERMINAL_PROMPT": "0"}
    finally:
        copy.unlink(missing_ok=True)


def bypassed_gateway_note(what: str) -> str:
    """The stderr note for a command that succeeded only without the gateway."""
    return (
        f"note: the latchkey gateway refused {what}; it succeeded without the gateway. "
        f"{RECONNECT_GITHUB}\n"
    )


def refused_twice_message(what: str, retry_failure: str) -> str:
    """The error for a command that failed through the gateway and again without it."""
    return (
        f"{what} failed at the latchkey gateway, and again without it. {RECONNECT_GITHUB} "
        f"Without the gateway: {retry_failure.strip()}"
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stderr or result.stdout).strip() or f"exit {result.returncode}"


def _run_git(
    args: Sequence[str], repo_root: Path, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        env={**env, "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        check=False,
    )


def _fetch(args: Sequence[str], repo_root: Path) -> None:
    what = f"`git {' '.join(args)}`"
    first = _run_git(args, repo_root, os.environ)
    if first.returncode == 0:
        return
    failure = _output(first)
    with env_without_gateway(failure) as direct_env:
        if direct_env is None:
            raise UpstreamFetchError(f"{what} failed: {failure}")
        retried = _run_git(args, repo_root, direct_env)
    if retried.returncode != 0:
        raise UpstreamFetchError(refused_twice_message(what, _output(retried)))
    sys.stderr.write(bypassed_gateway_note(what))


def fetch_upstream(repo_root: Path) -> None:
    """Add the ``upstream`` remote from ``system/config/parent.toml`` when it is missing,
    complete a shallow clone's history, and fetch upstream's tags, forced.

    A clone from a pool host baked before the full-history bake fix is shallow
    (``references/older-workspaces.md``). The shallow marker is repo-wide state in the
    common dir, which a worktree shares, so a worktree's call heals the whole workspace.
    CLEANUP: drop the ``--unshallow`` fetch with that reference's shallow-clone section.
    """
    has_upstream = _run_git(["remote", "get-url", "upstream"], repo_root, os.environ)
    if has_upstream.returncode != 0:
        _add_upstream(repo_root)
    common_dir = _run_git(
        ["rev-parse", "--path-format=absolute", "--git-common-dir"],
        repo_root,
        os.environ,
    )
    if (
        common_dir.returncode == 0
        and (Path(common_dir.stdout.strip()) / "shallow").is_file()
    ):
        _fetch(["fetch", "--unshallow", "upstream"], repo_root)
    _fetch(["fetch", "upstream", "--tags", "--force"], repo_root)


def _add_upstream(repo_root: Path) -> None:
    parent = repo_root / "system/config/parent.toml"
    try:
        url = tomllib.loads(parent.read_text(encoding="utf-8")).get("url")
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise UpstreamFetchError(
            f"this workspace has no `upstream` remote, and {parent} could not be read: {exc}"
        ) from exc
    if not isinstance(url, str) or not url:
        raise UpstreamFetchError(
            f"this workspace has no `upstream` remote, and {parent} names no `url`"
        )
    added = _run_git(["remote", "add", "upstream", url], repo_root, os.environ)
    if added.returncode != 0:
        raise UpstreamFetchError(
            f"could not add the `upstream` remote: {_output(added)}"
        )
