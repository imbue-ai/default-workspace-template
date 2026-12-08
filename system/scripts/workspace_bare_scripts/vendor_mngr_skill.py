"""Vendor the published Imbue Studio skill from the pinned mngr commit, or check the vendored copy.

``.agents/skills/imbue-studio/`` is a verbatim copy of
``apps/minds/skills_plugin/skills/imbue-studio/`` in the mngr repository (the skill's
``SKILL.md`` and every file beside it), kept in this tree so every harness that reads the
skills tree has it. Like the BuildKit lines
``set_mngr_pin.py`` moves, it is coupled to the mngr pin: this script is its one writer,
run by the mngr repo's ``scripts/bump_dwt_mngr_pin.py`` right after every pin move, and
its one checker, run by CI's ``pin-is-public`` job.

    vendor_mngr_skill.py --write --mngr-repo <checkout> --rev <commit>   # copy the skill at COMMIT
    vendor_mngr_skill.py --check                                          # compare against the pinned commit on GitHub
    vendor_mngr_skill.py --check --mngr-repo <checkout>                   # compare against a local checkout instead

``--write`` takes the commit explicitly because the pin may name a public export the
local checkout does not hold; ``--check`` reads the pin from ``pyproject.toml``. A private
pin is fetched with the ``MNGR_INTERNAL_GIT_TOKEN`` credential when the environment holds
one; without it, pass ``--mngr-repo``. A public pin's directory listing is fetched with
``GITHUB_TOKEN`` when the environment holds one, since GitHub lists a directory for few
callers without a token; its files are fetched without one.
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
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
PUBLIC_TOKEN_ENV_VAR = "GITHUB_TOKEN"
_FETCH_TIMEOUT_SECONDS = 60
_GIT_TIMEOUT_SECONDS = 60

# Reads the skill at one commit of the pinned repo, as each file's text by its path inside the
# skill's directory; injectable so the comparison is testable offline.
SkillReader = Callable[[GitPin], dict[str, str]]
# Fetches the text at a URL, sending a credential when given one; the third argument says
# what is being fetched, for the error.
Fetch = Callable[[str, str, str], str]


class VendoredSkillError(Exception):
    """The vendored skill could not be read, written, or does not match the pin."""


def raw_file_url(pin: GitPin, name: str) -> str:
    """The GitHub raw URL of one of the skill's files at the pinned commit."""
    return f"{pin.git_url.replace('https://github.com/', 'https://raw.githubusercontent.com/')}/{pin.rev}/{SKILL_SOURCE_DIR}/{name}"


def listing_url(pin: GitPin, directory: str) -> str:
    """The GitHub API URL that lists one directory of the pinned repo at the pinned commit."""
    return f"{pin.git_url.replace('https://github.com/', 'https://api.github.com/repos/')}/contents/{directory}?ref={pin.rev}"


def _github_token(pin: GitPin) -> str:
    """The credential to send GitHub for ``pin``; a private pin without one cannot be fetched."""
    if not pin.is_internal:
        return os.environ.get(PUBLIC_TOKEN_ENV_VAR, "")
    token = os.environ.get(INTERNAL_GIT_TOKEN_ENV_VAR, "")
    if not token:
        raise VendoredSkillError(
            f"the pin names the private repo and {INTERNAL_GIT_TOKEN_ENV_VAR} is unset; "
            "pass --mngr-repo <checkout> to compare locally"
        )
    return token


def _fetch(url: str, token: str, what: str) -> str:
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(
            request, timeout=_FETCH_TIMEOUT_SECONDS
        ) as response:
            return response.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise VendoredSkillError(f"could not fetch {what}: {exc}") from exc


def _github_file_paths(
    pin: GitPin, token: str, directory: str, fetch: Fetch
) -> list[str]:
    """Every file under ``directory`` at the pinned commit, by its path in the repo."""
    what = f"the listing of {directory} at {pin.rev[:12]}"
    try:
        entries = json.loads(fetch(listing_url(pin, directory), token, what))
        paths: list[str] = []
        for entry in entries:
            if entry["type"] == "dir":
                paths.extend(_github_file_paths(pin, token, entry["path"], fetch))
            else:
                paths.append(entry["path"])
    except (ValueError, KeyError, TypeError) as exc:
        raise VendoredSkillError(f"could not read {what}: {exc!r}") from exc
    return paths


def read_skill_from_github(pin: GitPin, fetch: Fetch = _fetch) -> dict[str, str]:
    """Fetch the skill's files at the pinned commit; a private pin needs the token in the environment."""
    token = _github_token(pin)
    names = [
        path.removeprefix(f"{SKILL_SOURCE_DIR}/")
        for path in _github_file_paths(pin, token, SKILL_SOURCE_DIR, fetch)
    ]
    return {
        name: fetch(
            raw_file_url(pin, name),
            token if pin.is_internal else "",
            f"{SKILL_SOURCE_DIR}/{name} at {pin.rev[:12]}",
        )
        for name in names
    }


def checkout_skill_reader(mngr_repo: Path) -> SkillReader:
    """A reader that takes the skill from a local mngr checkout at the pinned commit."""

    def git(pin: GitPin, *args: str) -> str:
        try:
            return subprocess.run(
                ["git", "-C", str(mngr_repo), *args],
                check=True,
                capture_output=True,
                encoding="utf-8",
                timeout=_GIT_TIMEOUT_SECONDS,
            ).stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise VendoredSkillError(
                f"could not read {SKILL_SOURCE_DIR} at {pin.rev[:12]} from {mngr_repo}: {exc}"
            ) from exc

    def read(pin: GitPin) -> dict[str, str]:
        listing = git(
            pin, "ls-tree", "-r", "-z", "--name-only", pin.rev, "--", SKILL_SOURCE_DIR
        )
        paths = [path for path in listing.split("\0") if path]
        if not paths:
            raise VendoredSkillError(
                f"{SKILL_SOURCE_DIR} holds no file at {pin.rev[:12]} in {mngr_repo}"
            )
        return {
            path.removeprefix(f"{SKILL_SOURCE_DIR}/"): git(
                pin, "show", f"{pin.rev}:{path}"
            )
            for path in paths
        }

    return read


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
        help="a local mngr checkout to read the skill from: required with --write; with --check, compared against instead of GitHub",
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
                else read_skill_from_github
            )
            check_vendored_skill(root, read_skill)
            print(f"{SKILL_VENDORED_DIR} matches the pinned mngr commit")
    except (MngrPinError, VendoredSkillError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
