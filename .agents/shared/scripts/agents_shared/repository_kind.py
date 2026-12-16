"""Say whether a GitHub repository holds a published app or a template, from the files at its root.

It reads only the root files that tell the two apart, from raw.githubusercontent.com (which serves a
repository's default branch as ``HEAD``), so it downloads no code and can run before the user is asked to
trust the source:

- ``app.toml`` -- an app;
- ``template.md`` or ``.mngr/settings.toml``, and no ``app.toml`` -- a template.

Usage:

    uv run --no-sync .agents/shared/scripts/agents_shared/repository_kind.py <url>

Prints ``app``, ``template`` or ``unknown`` and exits 0. ``unknown`` means the files cannot tell: the link is
not a github.com repository, the repository is private or gone (GitHub answers 404 for every file of one), or
it holds none of them. stderr says why when a file got an answer other than 200 or 404, or none.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from enum import Enum

APP_MARKER = "app.toml"
TEMPLATE_MARKERS = ("template.md", ".mngr/settings.toml")
_TIMEOUT_SECONDS = 10

_GITHUB_REPOSITORY = re.compile(
    r"^https?://(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)"
    r"(?:\.git)?/?(?:[/?#].*)?$"
)


class RepositoryKind(Enum):
    APP = "app"
    TEMPLATE = "template"
    UNKNOWN = "unknown"


def classify(statuses: Mapping[str, int | None]) -> RepositoryKind:
    """The kind of repository whose root files got these HTTP statuses (None: no answer)."""
    if statuses[APP_MARKER] == 200:
        return RepositoryKind.APP
    if statuses[APP_MARKER] == 404 and any(
        statuses[marker] == 200 for marker in TEMPLATE_MARKERS
    ):
        return RepositoryKind.TEMPLATE
    return RepositoryKind.UNKNOWN


def repository_kind(
    url: str, fetch_status: Callable[[str], int | None]
) -> RepositoryKind:
    """The kind of the repository at ``url``, reading each root file's status with ``fetch_status``."""
    match = _GITHUB_REPOSITORY.match(url.strip())
    if match is None:
        print(
            f"repository_kind.py: {url} is not a github.com repository link",
            file=sys.stderr,
        )
        return RepositoryKind.UNKNOWN
    root = f"https://raw.githubusercontent.com/{match['owner']}/{match['repo']}/HEAD"
    return classify(
        {
            name: fetch_status(f"{root}/{name}")
            for name in (APP_MARKER, *TEMPLATE_MARKERS)
        }
    )


def fetch_status(url: str) -> int | None:
    """The HTTP status a GET of ``url`` answers, or None when nothing answered."""
    try:
        with urllib.request.urlopen(url, timeout=_TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"repository_kind.py: {url} answered {e.code}", file=sys.stderr)
        return e.code
    except OSError as e:
        print(f"repository_kind.py: could not read {url}: {e}", file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "url", help="the repository's link, https://github.com/<owner>/<repo>"
    )
    args = parser.parse_args(argv)
    print(repository_kind(args.url, fetch_status).value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
