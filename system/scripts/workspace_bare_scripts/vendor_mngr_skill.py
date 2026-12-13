"""Vendor the published Imbue Studio skill from the pinned mngr commit, or check the vendored copy.

``.agents/skills/imbue-studio/`` is a verbatim copy of
``apps/minds/skills_plugin/skills/imbue-studio/`` in the mngr repository (the skill's
``SKILL.md`` and every file beside it), kept in this tree so every harness that reads the
skills tree has it. Like the BuildKit lines
``set_mngr_pin.py`` moves, it is coupled to the mngr pin: this script is its one writer,
run by the mngr repo's ``scripts/bump_dwt_mngr_pin.py`` right after every pin move, and
its one checker, run by CI's ``pin-is-public`` job.

    vendor_mngr_skill.py --write --mngr-repo <checkout> --rev <commit>   # copy the skill at COMMIT
    vendor_mngr_skill.py --check                                          # compare against the pinned commit, fetched from the pinned repo
    vendor_mngr_skill.py --check --mngr-repo <checkout>                   # compare against a local checkout instead

``--write`` takes the commit explicitly because the pin may name a public export the
local checkout does not hold; ``--check`` reads the pin from ``pyproject.toml``. A private
pin is fetched with the ``MNGR_INTERNAL_GIT_TOKEN`` credential when the environment holds
one; without it, pass ``--mngr-repo``.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path

from workspace_bare_scripts.list_mngr_plugins import (
    PYPROJECT_PATH,
    GitPin,
    MngrPinError,
    read_mngr_source,
)

SKILL_SOURCE_DIR = "apps/minds/skills_plugin/skills/imbue-studio"
SKILL_VENDORED_DIR = ".agents/skills/imbue-studio"
INTERNAL_GIT_TOKEN_ENV_VAR = "MNGR_INTERNAL_GIT_TOKEN"
_GIT_TIMEOUT_SECONDS = 120

# Reads the skill at one commit of the pinned repo, as each file's text by its path inside the
# skill's directory; injectable so the comparison is testable offline.
SkillReader = Callable[[GitPin], dict[str, str]]


class VendoredSkillError(Exception):
    """The vendored skill could not be read, written, or does not match the pin."""


def _git(
    repo: Path,
    pin: GitPin,
    *args: str,
    source: str,
    env: Mapping[str, str] | None = None,
) -> str:
    """Run git in ``repo``; ``source`` names, in its error, where the skill is read from."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            encoding="utf-8",
            timeout=_GIT_TIMEOUT_SECONDS,
            env=env,
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        detail = (getattr(exc, "stderr", None) or str(exc)).strip()
        raise VendoredSkillError(
            f"could not read {SKILL_SOURCE_DIR} at {pin.rev[:12]} from {source}: {detail}"
        ) from exc


def checkout_skill_reader(mngr_repo: Path, source: str | None = None) -> SkillReader:
    """A reader that takes the skill from a local mngr checkout at the pinned commit.

    ``source`` names where the checkout came from in errors; by default, the checkout itself.
    """
    named = source or str(mngr_repo)

    def read(pin: GitPin) -> dict[str, str]:
        listing = _git(
            mngr_repo,
            pin,
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            pin.rev,
            "--",
            SKILL_SOURCE_DIR,
            source=named,
        )
        paths = [path for path in listing.split("\0") if path]
        if not paths:
            raise VendoredSkillError(
                f"{SKILL_SOURCE_DIR} holds no file at {pin.rev[:12]} in {named}"
            )
        return {
            path.removeprefix(f"{SKILL_SOURCE_DIR}/"): _git(
                mngr_repo, pin, "show", f"{pin.rev}:{path}", source=named
            )
            for path in paths
        }

    return read


def git_auth_env(pin: GitPin, environ: Mapping[str, str]) -> dict[str, str]:
    """The environment for a git that fetches from ``pin``'s repo.

    A private pin's credential rides a URL rewrite carried by environment variables, as
    ``_mngr_git_auth.sh`` carries it for a build, so no config file is written.
    """
    env = dict(environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not pin.is_internal:
        return env
    token = environ.get(INTERNAL_GIT_TOKEN_ENV_VAR, "")
    if not token:
        raise VendoredSkillError(
            f"the pin names the private repo and {INTERNAL_GIT_TOKEN_ENV_VAR} is unset; "
            "pass --mngr-repo <checkout> to compare locally"
        )
    index = int(env.get("GIT_CONFIG_COUNT", "0"))
    authenticated_url = pin.git_url.replace(
        "https://", f"https://x-access-token:{token}@"
    )
    env[f"GIT_CONFIG_KEY_{index}"] = f"url.{authenticated_url}.insteadOf"
    env[f"GIT_CONFIG_VALUE_{index}"] = pin.git_url
    env["GIT_CONFIG_COUNT"] = str(index + 1)
    return env


def read_skill_from_pinned_repo(pin: GitPin) -> dict[str, str]:
    """Fetch the skill at the pinned commit from the pinned repo; a private pin needs the token in the environment.

    The fetch is the sparse, blob-filtered one ``fetch_mngr_assets.sh`` makes, so only the
    skill's own files are downloaded.
    """
    env = git_auth_env(pin, os.environ)
    with tempfile.TemporaryDirectory() as source_tree:
        repo = Path(source_tree)
        for args in (
            ("init", "-q"),
            ("remote", "add", "origin", pin.git_url),
            ("sparse-checkout", "set", "--no-cone", SKILL_SOURCE_DIR),
            ("fetch", "-q", "--depth=1", "--filter=blob:none", "origin", pin.rev),
            # The blob filter leaves the skill's files to be fetched at checkout.
            ("checkout", "-q", "FETCH_HEAD"),
        ):
            _git(repo, pin, *args, source=pin.git_url, env=env)
        return checkout_skill_reader(repo, source=pin.git_url)(pin)


def read_vendored_skill(root: Path) -> dict[str, str]:
    """The vendored copy as it is on disk, in the shape a reader returns; empty when there is none."""
    vendored = root / SKILL_VENDORED_DIR
    return {
        path.relative_to(vendored).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(vendored.rglob("*"))
        if path.is_file()
    }


def write_vendored_skill(root: Path, pin: GitPin, read_skill: SkillReader) -> bool:
    """Make the vendored copy the skill at ``pin``, file for file; returns whether the copy changed."""
    files = read_skill(pin)
    before = read_vendored_skill(root)
    if before == files:
        return False
    vendored = root / SKILL_VENDORED_DIR
    for name in before.keys() - files.keys():
        (vendored / name).unlink()
    for name, text in files.items():
        target = vendored / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for directory in sorted(vendored.rglob("*"), reverse=True):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    return True


def check_vendored_skill(root: Path, read_skill: SkillReader) -> None:
    """Raise VendoredSkillError unless the vendored copy equals the skill at the pinned commit."""
    pin = read_mngr_source((root / PYPROJECT_PATH).read_text())
    vendored = read_vendored_skill(root)
    if not vendored:
        raise VendoredSkillError(f"{SKILL_VENDORED_DIR} is missing")
    files = read_skill(pin)
    differing = sorted(
        name
        for name in vendored.keys() | files.keys()
        if vendored.get(name) != files.get(name)
    )
    if differing:
        raise VendoredSkillError(
            f"{SKILL_VENDORED_DIR} differs from {SKILL_SOURCE_DIR} at the pinned mngr commit {pin.rev[:12]} "
            f"in {', '.join(differing)}; "
            "re-run the pin move in the mngr repo (just dwt-mngr-pin*), which vendors the skill, rather than editing it here"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument(
        "--write",
        action="store_true",
        help="copy the skill at --rev from --mngr-repo over the vendored copy",
    )
    what.add_argument(
        "--check",
        action="store_true",
        help="fail unless the vendored copy matches the pinned commit",
    )
    parser.add_argument(
        "--repo-root", default=".", help="the workspace root (default: cwd)"
    )
    parser.add_argument(
        "--mngr-repo",
        help="a local mngr checkout to read the skill from: required with --write; with --check, compared against instead of the pinned repo",
    )
    parser.add_argument(
        "--rev", help="the mngr commit to copy the skill from (required with --write)"
    )
    args = parser.parse_args(argv)
    if args.rev and not args.write:
        parser.error(
            "--rev only applies to --write; --check compares against the pinned commit"
        )
    root = Path(args.repo_root).resolve()
    try:
        if args.write:
            if not args.mngr_repo or not args.rev:
                parser.error("--write needs --mngr-repo and --rev")
            pin = read_mngr_source((root / PYPROJECT_PATH).read_text())
            local_pin = GitPin(git_url=pin.git_url, rev=args.rev)
            if write_vendored_skill(
                root,
                local_pin,
                checkout_skill_reader(Path(args.mngr_repo).resolve()),
            ):
                print(SKILL_VENDORED_DIR)
        else:
            read_skill = (
                checkout_skill_reader(Path(args.mngr_repo).resolve())
                if args.mngr_repo
                else read_skill_from_pinned_repo
            )
            check_vendored_skill(root, read_skill)
            print(f"{SKILL_VENDORED_DIR} matches the pinned mngr commit")
    except (MngrPinError, VendoredSkillError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
