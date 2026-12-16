"""Tests for ``repository_kind.py``.

install-app and use-template hand a link to each other on this answer before the user is asked to trust it,
so the tests cover each answer GitHub can give for the three root files, and the link forms people paste.
"""

from collections.abc import Callable, Mapping

import pytest

from agents_shared.repository_kind import RepositoryKind, repository_kind

_RAW = "https://raw.githubusercontent.com/someone/thing/HEAD"


def _fetcher(
    statuses: Mapping[str, int | None], fetched: list[str]
) -> Callable[[str], int | None]:
    def fetch(url: str) -> int | None:
        fetched.append(url)
        return statuses[url.removeprefix(f"{_RAW}/")]

    return fetch


@pytest.mark.parametrize(
    ("app_toml", "template_md", "mngr_settings", "kind"),
    [
        (200, 404, 404, RepositoryKind.APP),
        (200, 200, 200, RepositoryKind.APP),
        (404, 200, 200, RepositoryKind.TEMPLATE),
        (404, 404, 200, RepositoryKind.TEMPLATE),
        (404, 200, 404, RepositoryKind.TEMPLATE),
        # Private, gone, or neither: GitHub answers 404 for every file.
        (404, 404, 404, RepositoryKind.UNKNOWN),
        # A template marker is not enough while app.toml could not be read.
        (None, 200, 200, RepositoryKind.UNKNOWN),
        (429, 200, 404, RepositoryKind.UNKNOWN),
        (None, None, None, RepositoryKind.UNKNOWN),
    ],
)
def test_the_root_files_decide_the_kind(
    app_toml: int | None,
    template_md: int | None,
    mngr_settings: int | None,
    kind: RepositoryKind,
) -> None:
    statuses = {
        "app.toml": app_toml,
        "template.md": template_md,
        ".mngr/settings.toml": mngr_settings,
    }
    fetched: list[str] = []
    assert (
        repository_kind("https://github.com/someone/thing", _fetcher(statuses, fetched))
        is kind
    )
    assert sorted(fetched) == sorted(f"{_RAW}/{name}" for name in statuses)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/someone/thing",
        "https://github.com/someone/thing/",
        "https://github.com/someone/thing.git",
        "https://www.github.com/someone/thing",
        "https://github.com/someone/thing/tree/main/system",
        " https://github.com/someone/thing\n",
    ],
)
def test_a_github_link_is_read_from_its_repository_root(url: str) -> None:
    fetched: list[str] = []
    statuses = {"app.toml": 200, "template.md": 404, ".mngr/settings.toml": 404}
    assert repository_kind(url, _fetcher(statuses, fetched)) is RepositoryKind.APP
    assert f"{_RAW}/app.toml" in fetched


def test_a_dotted_repository_name_keeps_its_dots() -> None:
    fetched: list[str] = []

    def fetch(url: str) -> int | None:
        fetched.append(url)
        return 404

    repository_kind("https://github.com/someone/thing.js.git", fetch)
    assert "https://raw.githubusercontent.com/someone/thing.js/HEAD/app.toml" in fetched


@pytest.mark.parametrize(
    "url",
    [
        "https://gitlab.com/someone/thing",
        "https://github.com/someone",
        "git@github.com:someone/thing.git",
        "",
    ],
)
def test_a_link_that_is_not_a_github_repository_is_unknown_without_a_request(
    url: str,
) -> None:
    fetched: list[str] = []
    assert repository_kind(url, _fetcher({}, fetched)) is RepositoryKind.UNKNOWN
    assert fetched == []
