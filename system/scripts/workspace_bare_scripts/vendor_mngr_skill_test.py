"""Tests for the vendored-skill writer and check: the committed copy of the Imbue Studio skill is
written from, and must equal, the skill's directory at the pinned mngr commit, read through an
injected reader so no test touches GitHub."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from workspace_bare_scripts import vendor_mngr_skill
from workspace_bare_scripts.list_mngr_plugins import GitPin

_PUBLIC_SHA = "a" * 40
_INTERNAL_SHA = "b" * 40
_PUBLIC_REPO = "https://github.com/imbue-ai/mngr"
_INTERNAL_REPO = "https://github.com/imbue-ai/mngr-internal"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


_SKILL = {"SKILL.md": "the skill\n", "references/create.md": "how to create\n"}


def _mngr_checkout_with_skill(path: Path, files: dict[str, str]) -> tuple[Path, str]:
    """A git checkout holding the skill at its mngr path in one commit; returns it with that commit."""
    path.mkdir()
    _git(path, "init", "-q")
    for name, text in files.items():
        target = path / vendor_mngr_skill.SKILL_SOURCE_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    (path / "README.md").write_text("not part of the skill\n")
    _git(path, "add", "-A")
    _git(
        path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "the skill"
    )
    return path, _git(path, "rev-parse", "HEAD")


def _write_pin(root: Path, repo_url: str, rev: str) -> None:
    (root / "pyproject.toml").write_text(
        "[tool.uv.sources]\n"
        f'imbue-mngr = {{ git = "{repo_url}", rev = "{rev}", subdirectory = "libs/mngr" }}\n'
    )


def _write_vendored(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / vendor_mngr_skill.SKILL_VENDORED_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def test_writing_copies_every_file_of_the_skill_at_the_given_commit(
    tmp_path: Path,
) -> None:
    pin = GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA)

    is_changed = vendor_mngr_skill.write_vendored_skill(
        tmp_path,
        pin,
        lambda pin: {"SKILL.md": f"skill at {pin.rev}\n", "references/a.md": "a\n"},
    )

    assert is_changed
    assert vendor_mngr_skill.read_vendored_skill(tmp_path) == {
        "SKILL.md": f"skill at {_PUBLIC_SHA}\n",
        "references/a.md": "a\n",
    }


def test_writing_removes_what_the_commit_no_longer_has(tmp_path: Path) -> None:
    _write_vendored(tmp_path, {**_SKILL, "references/old/gone.md": "gone upstream\n"})
    pin = GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA)

    is_changed = vendor_mngr_skill.write_vendored_skill(
        tmp_path, pin, lambda pin: _SKILL
    )

    assert is_changed
    assert vendor_mngr_skill.read_vendored_skill(tmp_path) == _SKILL
    assert not (
        tmp_path / vendor_mngr_skill.SKILL_VENDORED_DIR / "references" / "old"
    ).exists()


def test_writing_leaves_a_matching_copy_untouched(tmp_path: Path) -> None:
    _write_vendored(tmp_path, _SKILL)
    vendored = tmp_path / vendor_mngr_skill.SKILL_VENDORED_DIR / "SKILL.md"
    before = vendored.stat().st_mtime_ns
    pin = GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA)

    is_changed = vendor_mngr_skill.write_vendored_skill(
        tmp_path, pin, lambda pin: _SKILL
    )

    assert not is_changed
    assert vendored.stat().st_mtime_ns == before


def test_a_matching_copy_passes_the_check(tmp_path: Path) -> None:
    _write_pin(tmp_path, _PUBLIC_REPO, _PUBLIC_SHA)
    _write_vendored(tmp_path, _SKILL)

    vendor_mngr_skill.check_vendored_skill(tmp_path, lambda pin: _SKILL)


@pytest.mark.parametrize(
    ("vendored", "differing"),
    [
        pytest.param(
            {**_SKILL, "SKILL.md": "an edited skill\n"}, "SKILL.md", id="edited"
        ),
        pytest.param(
            {"SKILL.md": _SKILL["SKILL.md"]}, "references/create.md", id="not-copied"
        ),
        pytest.param(
            {**_SKILL, "references/stale.md": "gone upstream\n"},
            "references/stale.md",
            id="left-behind",
        ),
    ],
)
def test_a_differing_copy_fails_the_check_naming_the_file_and_the_pinned_commit(
    tmp_path: Path, vendored: dict[str, str], differing: str
) -> None:
    _write_pin(tmp_path, _PUBLIC_REPO, _PUBLIC_SHA)
    _write_vendored(tmp_path, vendored)

    with pytest.raises(vendor_mngr_skill.VendoredSkillError) as error:
        vendor_mngr_skill.check_vendored_skill(tmp_path, lambda pin: _SKILL)

    assert f"{_PUBLIC_SHA[:12]} in {differing};" in str(error.value)


def test_a_missing_copy_fails_the_check(tmp_path: Path) -> None:
    _write_pin(tmp_path, _PUBLIC_REPO, _PUBLIC_SHA)

    with pytest.raises(vendor_mngr_skill.VendoredSkillError, match="missing"):
        vendor_mngr_skill.check_vendored_skill(tmp_path, lambda pin: _SKILL)


def test_the_check_reads_the_pin_from_pyproject(tmp_path: Path) -> None:
    _write_pin(tmp_path, _INTERNAL_REPO, _INTERNAL_SHA)
    _write_vendored(tmp_path, _SKILL)
    seen: list[GitPin] = []

    def read(pin: GitPin) -> dict[str, str]:
        seen.append(pin)
        return _SKILL

    vendor_mngr_skill.check_vendored_skill(tmp_path, read)

    assert [(pin.git_url, pin.rev) for pin in seen] == [(_INTERNAL_REPO, _INTERNAL_SHA)]


def test_the_github_reader_walks_the_skill_s_directories_at_the_pinned_commit() -> None:
    pin = GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA)
    source = vendor_mngr_skill.SKILL_SOURCE_DIR
    api = f"https://api.github.com/repos/imbue-ai/mngr/contents/{source}"
    raw = f"https://raw.githubusercontent.com/imbue-ai/mngr/{_PUBLIC_SHA}/{source}"
    pages = {
        f"{api}?ref={_PUBLIC_SHA}": json.dumps(
            [
                {"type": "file", "path": f"{source}/SKILL.md"},
                {"type": "dir", "path": f"{source}/references"},
            ]
        ),
        f"{api}/references?ref={_PUBLIC_SHA}": json.dumps(
            [{"type": "file", "path": f"{source}/references/create.md"}]
        ),
        f"{raw}/SKILL.md": _SKILL["SKILL.md"],
        f"{raw}/references/create.md": _SKILL["references/create.md"],
    }

    files = vendor_mngr_skill.read_skill_from_github(
        pin, lambda url, token, what: pages[url]
    )

    assert files == _SKILL


def test_a_listing_github_did_not_answer_with_names_the_directory_and_commit() -> None:
    pin = GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA)

    with pytest.raises(vendor_mngr_skill.VendoredSkillError) as error:
        vendor_mngr_skill.read_skill_from_github(
            pin, lambda url, token, what: '{"message": "Not Found"}'
        )

    assert f"{vendor_mngr_skill.SKILL_SOURCE_DIR} at {_PUBLIC_SHA[:12]}" in str(
        error.value
    )


def test_only_a_private_pin_s_files_are_fetched_with_its_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(vendor_mngr_skill.INTERNAL_GIT_TOKEN_ENV_VAR, "private-token")
    monkeypatch.setenv(vendor_mngr_skill.PUBLIC_TOKEN_ENV_VAR, "public-token")
    source = vendor_mngr_skill.SKILL_SOURCE_DIR
    tokens_by_host: dict[str, set[str]] = {}

    def fetch(url: str, token: str, what: str) -> str:
        tokens_by_host.setdefault(url.split("/")[2], set()).add(token)
        if url.startswith("https://api.github.com/"):
            return json.dumps([{"type": "file", "path": f"{source}/SKILL.md"}])
        return "the skill\n"

    vendor_mngr_skill.read_skill_from_github(
        GitPin(git_url=_INTERNAL_REPO, rev=_INTERNAL_SHA), fetch
    )
    assert tokens_by_host == {
        "api.github.com": {"private-token"},
        "raw.githubusercontent.com": {"private-token"},
    }

    tokens_by_host.clear()
    vendor_mngr_skill.read_skill_from_github(
        GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA), fetch
    )
    assert tokens_by_host == {
        "api.github.com": {"public-token"},
        "raw.githubusercontent.com": {""},
    }


def test_a_private_pin_without_a_token_asks_for_a_local_checkout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(vendor_mngr_skill.INTERNAL_GIT_TOKEN_ENV_VAR, raising=False)
    pin = GitPin(git_url=_INTERNAL_REPO, rev=_INTERNAL_SHA)

    with pytest.raises(vendor_mngr_skill.VendoredSkillError, match="--mngr-repo"):
        vendor_mngr_skill.read_skill_from_github(pin)


def test_the_checkout_reader_reads_the_skill_s_files_at_the_commit(
    tmp_path: Path,
) -> None:
    checkout, sha = _mngr_checkout_with_skill(tmp_path / "mngr", _SKILL)
    (checkout / vendor_mngr_skill.SKILL_SOURCE_DIR / "SKILL.md").write_text(
        "edited since\n"
    )

    read = vendor_mngr_skill.checkout_skill_reader(checkout)

    assert read(GitPin(git_url=_PUBLIC_REPO, rev=sha)) == _SKILL


def test_the_checkout_reader_names_the_commit_it_cannot_read(tmp_path: Path) -> None:
    checkout, _ = _mngr_checkout_with_skill(tmp_path / "mngr", _SKILL)

    read = vendor_mngr_skill.checkout_skill_reader(checkout)

    with pytest.raises(vendor_mngr_skill.VendoredSkillError, match=_PUBLIC_SHA[:12]):
        read(GitPin(git_url=_PUBLIC_REPO, rev=_PUBLIC_SHA))


def test_writing_from_the_command_line_copies_the_skill_and_prints_its_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, sha = _mngr_checkout_with_skill(tmp_path / "mngr", _SKILL)
    root = tmp_path / "template"
    root.mkdir()
    _write_pin(root, _PUBLIC_REPO, _PUBLIC_SHA)
    argv = [
        "--write",
        "--mngr-repo",
        str(checkout),
        "--rev",
        sha,
        "--repo-root",
        str(root),
    ]

    assert vendor_mngr_skill.main(argv) == 0

    assert vendor_mngr_skill.read_vendored_skill(root) == _SKILL
    assert capsys.readouterr().out == f"{vendor_mngr_skill.SKILL_VENDORED_DIR}\n"
    assert vendor_mngr_skill.main(argv) == 0
    assert capsys.readouterr().out == ""


def test_the_check_refuses_a_commit_argument(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        vendor_mngr_skill.main(
            ["--check", "--rev", _PUBLIC_SHA, "--repo-root", str(tmp_path)]
        )

    assert exit_info.value.code == 2
