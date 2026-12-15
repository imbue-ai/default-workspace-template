"""Unit tests for the deterministic update-self helpers.

Covers the pieces the flow relies on being exactly right: target-tag
resolution (latest stable, prereleases excluded, semver not lexical order), the
merged-vs-pulled-in classification, the path -> change-class mapping, and the
skill bootstrap that extracts the target ref's own copy of the flow.
"""

from __future__ import annotations

import configparser
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

import pytest
from oom_priority.ledger import append_shed_record

from update_self_skill import (
    npm_workspace,
    tool_env,
    update_agent_upgrade,
    update_apply,
    update_apply_contract,
    update_banding,
    update_classification,
    update_environment,
    update_frontend_layout,
    update_layout,
    update_ledger,
    update_machine,
    update_probes,
    update_program_restore,
    update_runtime,
    update_self,
    update_target,
    venv_links,
)

_PACKAGE_DIR = Path(__file__).parent
# ``.agents/skills/update-self/python/update_self_skill/`` -> the skill dir and the workspace root.
_SKILL_DIR = _PACKAGE_DIR.parents[1]
_WORKSPACE_ROOT = _PACKAGE_DIR.parents[4]

# The real tree's frontend build, as the apply reads it from the tree it applies.
_LAYOUT = update_frontend_layout.read_frontend_layout(_WORKSPACE_ROOT)


def _layout_bundle(app: str) -> update_frontend_layout.FrontendBundle:
    return next(bundle for bundle in _LAYOUT.bundles if bundle.app == app)


_SHELL_BUNDLE = _layout_bundle("system_interface")
_CHAT_BUNDLE = _layout_bundle("chat")
# Where the shell's and the chat's builds leave their page; every fixture bundle has one.
_SHELL_PAGE = f"{_SHELL_BUNDLE.static_dir}/index.html"
_CHAT_PAGE = f"{_CHAT_BUNDLE.static_dir}/index.html"


# resolve_target


def test_resolve_target_takes_the_release_the_ceiling_names() -> None:
    # Not the newest tag upstream: the one the workspace's channel is on, even with
    # newer releases sitting right beside it.
    tags = ["minds-v0.3.6", "minds-v0.3.7", "minds-v0.4.0"]
    result = update_target.resolve_target(None, tags, ceiling="minds-v0.3.7")
    assert result == update_target.ResolvedTarget(
        "minds-v0.3.7", "tag", "minds-v0.3.7", False
    )


def test_resolve_target_takes_a_prerelease_ceiling_to_its_own_prerelease_template() -> (
    None
):
    # A ceiling that names an rc is a release like any other, so the workspace takes
    # that rc template rather than the stable release before it.
    tags = ["minds-v0.3.9", "minds-v0.4.0-rc1", "minds-v0.4.0"]
    result = update_target.resolve_target(None, tags, ceiling="minds-v0.4.0-rc1")
    assert result.ref == "minds-v0.4.0-rc1"


def test_a_ceiling_release_missing_upstream_is_a_fault_not_a_refusal() -> None:
    # The ceiling names a release the template upstream does not carry: it was
    # never published as claimed, so the skill is told, and no other release
    # is quietly substituted.
    try:
        update_target.resolve_target(
            None, ["minds-v0.3.8", "minds-v0.4.0"], ceiling="minds-v0.3.9"
        )
    except update_target.CeilingNotReleasedError as exc:
        message = str(exc)
        assert "minds-v0.3.9" in message
        assert "no such tag" in message
        assert not isinstance(exc, update_target.NoUpdateTargetError)
    else:
        raise AssertionError(
            "expected a fault when the ceiling's release is missing upstream"
        )


def test_a_ceiling_naming_no_release_is_a_fault() -> None:
    # A development build of Imbue Studio pins its branch. There is no release to
    # match, and which ref such a workspace should take is the skill's call, not
    # this script's.
    try:
        update_target.resolve_target(
            None, ["minds-v0.3.9", "minds-v0.4.0"], ceiling="main"
        )
    except update_target.CeilingNotReleasedError as exc:
        assert "not a release tag" in str(exc)
    else:
        raise AssertionError("expected a fault when the ceiling names no release")


def test_resolve_target_override_main_is_remote_qualified_branch() -> None:
    # Must resolve to the remote branch, not the stale local `main`.
    assert update_target.resolve_target("main", ["minds-v0.3.7"]) == (
        update_target.ResolvedTarget("upstream/main", "branch")
    )
    assert update_target.resolve_target(
        "main", ["minds-v0.3.7"], remote="official"
    ) == update_target.ResolvedTarget("official/main", "branch")


def test_resolve_target_override_known_tag_vs_arbitrary_ref() -> None:
    tags = ["minds-v0.3.6", "minds-v0.3.7"]
    assert update_target.resolve_target("minds-v0.3.6", tags).kind == "tag"
    # An override git can validate later but that is not a known tag/main.
    passthrough = update_target.resolve_target("abc1234", tags)
    assert passthrough == update_target.ResolvedTarget("abc1234", "ref")


def test_override_above_the_ceiling_is_flagged_but_not_blocked() -> None:
    tags = ["minds-v0.3.9", "minds-v0.4.0"]
    newer = update_target.resolve_target("minds-v0.4.0", tags, ceiling="minds-v0.3.9")
    assert newer.ref == "minds-v0.4.0"
    assert newer.exceeds_ceiling is True


def test_override_at_or_below_the_ceiling_is_not_flagged() -> None:
    tags = ["minds-v0.3.6", "minds-v0.3.9"]
    older = update_target.resolve_target("minds-v0.3.6", tags, ceiling="minds-v0.3.9")
    assert older.exceeds_ceiling is False
    at_ceiling = update_target.resolve_target(
        "minds-v0.3.9", tags, ceiling="minds-v0.3.9"
    )
    assert at_ceiling.exceeds_ceiling is False


def test_unprovable_overrides_are_flagged() -> None:
    # `main` and a bare commit carry no version, so the ceiling cannot vouch for
    # them; they must surface for confirmation rather than pass silently.
    tags = ["minds-v0.3.9"]
    assert (
        update_target.resolve_target(
            "main", tags, ceiling="minds-v0.3.9"
        ).exceeds_ceiling
        is True
    )
    assert (
        update_target.resolve_target(
            "abc1234", tags, ceiling="minds-v0.3.9"
        ).exceeds_ceiling
        is True
    )
    # A prerelease, by contrast, *is* provable -- it carries a real version, and
    # 0.3.7-rc1 sits below the 0.3.9 ceiling -- so it is not flagged.
    assert (
        update_target.resolve_target(
            "minds-v0.3.7-rc1", tags, ceiling="minds-v0.3.9"
        ).exceeds_ceiling
        is False
    )


def test_overrides_are_never_flagged_without_a_ceiling() -> None:
    assert (
        update_target.resolve_target(
            "main", ["minds-v0.3.9"], ceiling=None
        ).exceeds_ceiling
        is False
    )


# read_channel_template_ref


def _install_fake_latchkey(
    monkeypatch, directory: Path, body: str, status: str, exit_code: int = 0
) -> None:
    """Put a stub ``latchkey`` on PATH that mimics the real curl passthrough.

    The real ``latchkey curl`` forwards its arguments to ``curl`` and passes curl's
    exit code, stdout and stderr back. The stub honors the two the fetch depends on
    -- ``--output <file>`` for the body and ``--write-out %{http_code}`` for the
    status on stdout -- so the test exercises the actual subprocess call.
    """
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "latchkey"
    lines = [
        "#!/usr/bin/env python3",
        "import sys",
        "argv = sys.argv[1:]",
        "out = argv[argv.index('--output') + 1]",
        f"open(out, 'w').write({body!r})",
        f"sys.stdout.write({status!r})",
    ]
    if exit_code:
        lines.append("sys.stderr.write('connection refused')")
        lines.append(f"sys.exit({exit_code})")
    script.write_text("\n".join(lines) + "\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")


@pytest.fixture(autouse=True)
def no_desktop_answers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No Imbue Studio desktop app answers a workspace under test unless the test stages one, so a workspace with
    no update settings never reaches for whatever ``latchkey`` this machine has."""
    _install_fake_latchkey(
        monkeypatch, tmp_path / "no-desktop-bin", body="", status="000", exit_code=7
    )


def _write_update_state(repo_root: Path, name: str, content: dict[str, object]) -> None:
    path = repo_root / "data" / ".state" / "update-apply" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content))


def _stage_channel_version(
    repo_root: Path,
    template_ref: str,
    *,
    channel: str = "stable",
    error: str = "",
) -> None:
    """Leave ``repo_root`` as a workspace whose update settings follow ``channel`` and whose dispatcher last
    read ``template_ref`` for it ('' with an ``error`` for a read that never succeeded)."""
    feed_base_url = "https://feed.example/updates"
    _write_update_state(
        repo_root,
        "settings.json",
        {
            "schema": 1,
            "channel": channel,
            "feed_base_url": feed_base_url,
            "is_auto_update_enabled": True,
            "is_auto_update_enabled_here": None,
            "window_start_hour": 2,
            "window_end_hour": 5,
        },
    )
    _write_update_state(
        repo_root,
        "channel-version.json",
        {
            "schema": 1,
            "channel": channel,
            "feed_base_url": feed_base_url,
            "template_ref": template_ref,
            "read_at": 1_792_000_000.0 if template_ref else None,
            "checked_at": 1_792_000_000.0,
            "error": error,
        },
    )


def _init_workspace_repo(
    root: Path, *, merged_tags: tuple[str, ...], unmerged_tags: tuple[str, ...]
) -> None:
    """Init a workspace repo whose HEAD carries local work on top of ``merged_tags``.

    A template base it was created from (``merged_tags``, ancestors of ``HEAD``),
    its own commits on top, and releases upstream has cut since on a line that has
    *not* been merged (``unmerged_tags``). Both sets are visible to ``git tag
    --list``, so target selection sees them all while the already-merged check can
    still tell them apart.
    """

    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    root.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", "workspace")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    _git("commit", "--allow-empty", "-q", "-m", "template base")
    for tag in merged_tags:
        _git("tag", tag)
    _git("checkout", "-q", "-b", "upstream-line")
    _git("commit", "--allow-empty", "-q", "-m", "upstream release")
    for tag in unmerged_tags:
        _git("tag", tag)
    _git("checkout", "-q", "workspace")
    _git("commit", "--allow-empty", "-q", "-m", "local work")


def test_the_default_target_is_the_release_the_workspaces_channel_is_on(
    tmp_path: Path,
) -> None:
    _stage_channel_version(tmp_path, "minds-v0.3.9")

    assert update_target.read_channel_template_ref(tmp_path) == "minds-v0.3.9"


def test_a_workspace_with_no_update_settings_has_no_channel_to_take_a_version_from(
    tmp_path: Path,
) -> None:
    with pytest.raises(update_target.ChannelVersionUnavailableError) as raised:
        update_target.read_channel_template_ref(tmp_path)

    assert "holds no update settings" in str(raised.value)
    assert "name the version to update to" in str(raised.value)


def test_a_channel_whose_file_was_never_read_names_no_version_and_says_why(
    tmp_path: Path,
) -> None:
    _stage_channel_version(tmp_path, "", error="HTTP Error 404: Not Found")

    with pytest.raises(update_target.ChannelVersionUnavailableError) as raised:
        update_target.read_channel_template_ref(tmp_path)

    message = str(raised.value)
    assert "has read no version for its release channel (stable)" in message
    assert "HTTP Error 404: Not Found" in message


def test_a_workspace_whose_settings_name_no_release_feed_is_not_told_to_try_again_later(
    tmp_path: Path,
) -> None:
    _stage_channel_version(tmp_path, "minds-v0.3.9")
    settings_path = tmp_path / "data" / ".state" / "update-apply" / "settings.json"
    settings = json.loads(settings_path.read_text())
    settings_path.write_text(json.dumps({**settings, "feed_base_url": ""}))

    with pytest.raises(update_target.ChannelVersionUnavailableError) as raised:
        update_target.read_channel_template_ref(tmp_path)

    message = str(raised.value)
    assert "name no release feed" in message
    assert "Name the version to update to" in message
    assert "again later" not in message


def test_a_version_read_for_another_channel_is_not_the_workspaces(
    tmp_path: Path,
) -> None:
    """The settings moved to beta after the dispatcher last read stable: stable's version is not beta's."""
    _stage_channel_version(tmp_path, "minds-v0.3.9")
    settings_path = tmp_path / "data" / ".state" / "update-apply" / "settings.json"
    settings = json.loads(settings_path.read_text())
    settings_path.write_text(json.dumps({**settings, "channel": "beta"}))

    with pytest.raises(update_target.ChannelVersionUnavailableError) as raised:
        update_target.read_channel_template_ref(tmp_path)

    assert "(beta)" in str(raised.value)
    assert "minds-v0.3.9" not in str(raised.value)


def test_a_version_last_read_is_taken_when_the_feed_has_since_gone_down(
    tmp_path: Path,
) -> None:
    _stage_channel_version(tmp_path, "minds-v0.3.9", error="the feed is down")

    assert update_target.read_channel_template_ref(tmp_path) == "minds-v0.3.9"


def test_resolve_target_cli_reads_the_ceiling_from_the_workspaces_channel(
    tmp_path, capsys
) -> None:
    """End to end: with no ``--ceiling``, the CLI takes the channel's version and caps on it.

    The workspace sits *behind* the ceiling (created from 0.3.5, channel on 0.3.9), so
    the capped target is a real update and the pass proceeds -- otherwise this
    would be asserting the already-merged refusal's territory instead. The output
    carries nothing about 0.4.0, the release above the ceiling.
    """
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo,
        merged_tags=("minds-v0.3.5",),
        unmerged_tags=("minds-v0.3.9", "minds-v0.4.0"),
    )
    _stage_channel_version(repo, "minds-v0.3.9")

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "ref": "minds-v0.3.9",
        "kind": "tag",
        "ceiling": "minds-v0.3.9",
        "exceeds_ceiling": False,
    }


@pytest.mark.parametrize(
    "unmerged_tags", [(), ("minds-v0.4.0",)], ids=["newest-upstream", "capped"]
)
def test_resolve_target_cli_refuses_when_already_on_the_ceiling_release(
    tmp_path, capsys, unmerged_tags
) -> None:
    """A workspace at the ceiling hears the same refusal whether or not a newer release exists.

    Created from 0.3.9, channel on 0.3.9: the default target is the release the
    workspace is already on. A 0.4.0 upstream is above the ceiling, so it is
    treated as absent.
    """
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo, merged_tags=("minds-v0.3.9",), unmerged_tags=unmerged_tags
    )
    _stage_channel_version(repo, "minds-v0.3.9")

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 1
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        "error: this workspace is already on minds-v0.3.9; nothing to update"
        in captured.err
    )
    assert "minds-v0.4.0" not in captured.err
    assert "Traceback" not in captured.err


def test_resolve_target_cli_does_not_block_an_override_it_is_already_on(
    tmp_path, capsys
) -> None:
    """An override names a ref explicitly, and that rule outranks saving a no-op merge.

    Blocking here would make ``--override`` unusable for the one case it is most
    needed in: re-running a landing that half-finished.
    """
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo, merged_tags=("minds-v0.3.9",), unmerged_tags=("minds-v0.4.0",)
    )
    _stage_channel_version(repo, "minds-v0.3.9")

    assert (
        update_self.main(
            [
                "resolve-target",
                "--local-tags",
                "--repo-root",
                str(repo),
                "--override",
                "minds-v0.3.9",
            ]
        )
        == 0
    )

    assert json.loads(capsys.readouterr().out)["ref"] == "minds-v0.3.9"


def test_resolve_target_cli_exits_nonzero_with_a_readable_message_when_blocked(
    tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 1
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "holds no update settings" in captured.err
    # A refusal, not a crash: no traceback for the lead to relay.
    assert "Traceback" not in captured.err


def test_resolve_target_cli_takes_an_override_in_a_workspace_that_has_read_no_channel(
    tmp_path, capsys
) -> None:
    """The user named the version, so having no channel's version to compare it against is not a fault.

    This is also Step 3a's re-check of an older workspace updating to this release: the staged copy runs in a
    tree whose template predates the update settings.
    """
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo, merged_tags=("minds-v0.3.5",), unmerged_tags=("minds-v0.3.9",)
    )

    assert (
        update_self.main(
            [
                "resolve-target",
                "--local-tags",
                "--repo-root",
                str(repo),
                "--override",
                "minds-v0.3.9",
            ]
        )
        == 0
    )

    assert json.loads(capsys.readouterr().out) == {
        "ref": "minds-v0.3.9",
        "kind": "tag",
        "ceiling": None,
        "exceeds_ceiling": False,
    }


def _clone_workspace_with_upstream_branch(
    tmp_path: Path, branch: str
) -> tuple[Path, Path]:
    """An upstream template carrying ``branch``, and a workspace cloned from it.

    The workspace fetched ``branch`` (so ``upstream/<branch>`` exists) but never
    checked it out, as on a real workspace: there is no local branch of that name.
    ``branch`` carries a different copy of the update-self skill from ``main``'s.
    """
    upstream = tmp_path / "upstream"
    _init_repo_with_skill(upstream, skill_body="MAIN FLOW\n")
    _git_in(upstream, "branch", "-M", "main")
    _git_in(upstream, "checkout", "-q", "-b", branch)
    (upstream / update_self.SKILL_DIR_REL / "SKILL.md").write_text(
        "BRANCH FLOW\n", encoding="utf-8"
    )
    _git_in(upstream, "commit", "-q", "-am", "fix the flow on the branch")
    _git_in(upstream, "checkout", "-q", "main")
    workspace = tmp_path / "workspace"
    subprocess.run(
        ["git", "clone", "-q", "-o", "upstream", str(upstream), str(workspace)],
        check=True,
        capture_output=True,
    )
    _git_in(workspace, "config", "user.email", "test@example.com")
    _git_in(workspace, "config", "user.name", "test")
    return upstream, workspace


def _resolve_override(workspace: Path, override: str, capsys) -> dict:
    # ``--ceiling`` stands in for the channel's version, so no update state is read.
    assert (
        update_self.main(
            [
                "resolve-target",
                "--local-tags",
                "--ceiling",
                "minds-v1.0.0",
                "--override",
                override,
                "--repo-root",
                str(workspace),
            ]
        )
        == 0
    )
    return json.loads(capsys.readouterr().out)


def test_a_branch_override_the_workspace_only_has_upstream_resolves_and_hands_off(
    tmp_path, capsys
) -> None:
    """The branch the user picked resolves everywhere the pass uses ``$REF``.

    A bare name with no local branch behind it resolves nowhere, so handing it
    back verbatim would make the hand-off quietly keep the workspace's own copy
    of the flow instead of the branch's.
    """
    upstream, workspace = _clone_workspace_with_upstream_branch(
        tmp_path, "electric-husky"
    )

    target = _resolve_override(workspace, "electric-husky", capsys)

    ref = target["ref"]
    assert ref == "upstream/electric-husky"
    assert target["exceeds_ceiling"] is True
    assert _git_in(workspace, "rev-parse", f"{ref}^{{commit}}") == _git_in(
        upstream, "rev-parse", "electric-husky"
    )

    # Step 2a stages the branch's own flow.
    staging = tmp_path / "staging"
    assert (
        update_self.main(
            [
                "bootstrap-skill",
                "--ref",
                ref,
                "--dest",
                str(staging),
                "--repo-root",
                str(workspace),
            ]
        )
        == 0
    )
    staged = json.loads(capsys.readouterr().out)
    assert staged["differs"] is True
    assert Path(staged["skill_dir"], "SKILL.md").read_text() == "BRANCH FLOW\n"

    # Step 3a's re-check hands the qualified ref back unchanged.
    assert _resolve_override(workspace, ref, capsys)["ref"] == ref

    # The worker merges it from its own worktree of the same repo.
    worker = tmp_path / "worker"
    _git_in(workspace, "worktree", "add", "-q", "-b", "mngr/update-self", str(worker))
    _git_in(worker, "merge", "-q", "--no-edit", ref)
    assert (worker / update_self.SKILL_DIR_REL / "SKILL.md").read_text() == (
        "BRANCH FLOW\n"
    )


def test_a_bare_branch_override_takes_the_remote_over_a_stale_local_branch(
    tmp_path, capsys
) -> None:
    # A local branch of the same name is a copy the fetch never advances, so
    # the remote is what was picked.
    upstream, workspace = _clone_workspace_with_upstream_branch(
        tmp_path, "electric-husky"
    )
    _git_in(workspace, "branch", "electric-husky", "upstream/electric-husky")
    _git_in(upstream, "checkout", "-q", "electric-husky")
    _git_in(upstream, "commit", "-q", "--allow-empty", "-m", "a later fix")
    _git_in(workspace, "fetch", "-q", "upstream")

    ref = _resolve_override(workspace, "electric-husky", capsys)["ref"]

    assert _git_in(workspace, "rev-parse", ref) == _git_in(
        upstream, "rev-parse", "electric-husky"
    )


def test_an_override_the_remote_has_no_branch_for_is_kept_as_given(
    tmp_path, capsys
) -> None:
    _, workspace = _clone_workspace_with_upstream_branch(tmp_path, "electric-husky")
    _git_in(workspace, "branch", "my-local-work")
    sha = _git_in(workspace, "rev-parse", "HEAD")

    # The clone's ``upstream/HEAD`` is a symref, not a branch to qualify onto.
    for override in (
        sha,
        "upstream/electric-husky",
        "my-local-work",
        "HEAD",
        "no-such-ref",
    ):
        assert _resolve_override(workspace, override, capsys)["ref"] == override


# classify_path


def test_classify_path_reveal_classes() -> None:
    cases = {
        "system/apps/system_interface/src/App.tsx": update_classification.CLASS_SYSTEM_INTERFACE,
        "system/supervisord.conf": update_classification.CLASS_SERVICE,
        # A program's own drop-in is a service change like the main config is:
        # it needs the same services-agent restart to take effect.
        "system/supervisord.conf.d/host-backup.conf": update_classification.CLASS_SERVICE,
        "system/libs/bootstrap/src/bootstrap/main.py": update_classification.CLASS_SERVICE,
        "system/scripts/forward_port.py": update_classification.CLASS_SHARED_RUNTIME,
        ".agents/skills/update-self/SKILL.md": update_classification.CLASS_SHARED_RUNTIME,
        "system/services/oom_priority/src/oom_priority/ledger.py": update_classification.CLASS_SHARED_RUNTIME,
        # Provisioning files: the toolchain entry point (would otherwise read as
        # shared_runtime under system/scripts/) and the .mngr/ create config (would
        # otherwise fall through to other) -- both need the provisioner reveal.
        # The installers the entry point chains stay shared_runtime; the apply
        # keys its provisioner re-run on them separately (read_provisioner_inputs).
        "system/scripts/setup_system.sh": update_classification.CLASS_PROVISIONER,
        "system/scripts/install_secret_scanners.sh": update_classification.CLASS_SHARED_RUNTIME,
        "system/scripts/_provision_guard.sh": update_classification.CLASS_SHARED_RUNTIME,
        ".mngr/settings.toml": update_classification.CLASS_PROVISIONER,
        "system/Dockerfile": update_classification.CLASS_DOCKERFILE,
        "CLAUDE.md": update_classification.CLASS_DOCS,
        "CHANGELOG.md": update_classification.CLASS_DOCS,
        "UNABRIDGED_CHANGELOG.md": update_classification.CLASS_DOCS,
        "changelog/some-entry.md": update_classification.CLASS_DOCS,
        "system/config/parent.toml": update_classification.CLASS_OTHER,
        # A README is docs even under a prefix with its own reveal class --
        # it must never trigger that class's reveal action (e.g. a service
        # restart for system/libs/bootstrap/README.md).
        "system/libs/bootstrap/README.md": update_classification.CLASS_DOCS,
        "system/apps/system_interface/README.md": update_classification.CLASS_DOCS,
        # Changelog entries likewise, in every project's bucket -- a release
        # ships them under runtime prefixes, so without this nearly every update
        # would restart a service (or run an impact analysis) over markdown.
        ".agents/changelog/some-entry.md": update_classification.CLASS_DOCS,
        "system/libs/bootstrap/changelog/some-entry.md": update_classification.CLASS_DOCS,
        "system/apps/system_interface/changelog/some-entry.md": update_classification.CLASS_DOCS,
        # But the match is one level deep and markdown-only, so an app that
        # happens to be *named* changelog still reveals as code.
        "system/apps/changelog/main.py": update_classification.CLASS_SHARED_RUNTIME,
    }
    for path, expected in cases.items():
        assert update_classification.classify_path(path).reveal_class == expected, path


def test_classify_path_project_mapping() -> None:
    assert (
        update_classification.classify_path(
            "system/apps/system_interface/foo.py"
        ).project
        == "system/apps/system_interface"
    )
    assert (
        update_classification.classify_path(
            "system/apps/chat/imbue/chat/server.py"
        ).project
        == "system/apps/chat"
    )
    assert (
        update_classification.classify_path("system/scripts/forward_port.py").project
        == "."
    )


def test_classify_path_manifest_flag() -> None:
    assert update_classification.classify_path(
        "system/apps/system_interface/pyproject.toml"
    ).is_manifest
    assert update_classification.classify_path("pyproject.toml").is_manifest
    assert not update_classification.classify_path(
        "system/scripts/forward_port.py"
    ).is_manifest


# classify_merge


def test_classify_merge_splits_merged_and_pulled_in() -> None:
    upstream_changed = [
        "system/apps/system_interface/src/App.tsx",  # also local -> merged
        "system/scripts/forward_port.py",  # upstream only -> pulled in
        "system/supervisord.conf",  # upstream only -> pulled in
    ]
    local_changed = [
        "system/apps/system_interface/src/App.tsx",
        "PURPOSE.md",  # local only, not an upstream update
    ]
    result = update_classification.classify_merge(upstream_changed, local_changed)

    merged_paths = [entry["path"] for entry in result.merged]
    pulled_paths = [entry["path"] for entry in result.pulled_in]
    assert merged_paths == ["system/apps/system_interface/src/App.tsx"]
    assert pulled_paths == ["system/scripts/forward_port.py", "system/supervisord.conf"]
    # A file only local changed is not surfaced as an upstream update at all.
    assert "PURPOSE.md" not in merged_paths + pulled_paths
    # Any both-sides file means merge work happened, so the review gates run.
    assert result.has_merge_work is True


def test_classify_merge_summary_fields() -> None:
    upstream_changed = [
        "system/apps/system_interface/src/App.tsx",  # merged
        "system/apps/chat/imbue/chat/server.py",  # merged
        "system/scripts/forward_port.py",  # pulled in
    ]
    local_changed = [
        "system/apps/system_interface/src/App.tsx",
        "system/apps/chat/imbue/chat/server.py",
    ]
    result = update_classification.classify_merge(upstream_changed, local_changed)
    assert result.reveal_classes_merged == [
        update_classification.CLASS_SHARED_RUNTIME,
        update_classification.CLASS_SYSTEM_INTERFACE,
    ]
    assert result.reveal_classes_pulled_in == [
        update_classification.CLASS_SHARED_RUNTIME
    ]
    assert result.projects_to_validate == [
        "system/apps/chat",
        "system/apps/system_interface",
    ]


def test_classify_merge_surfaces_provisioner_bump() -> None:
    # The motivating case: upstream bumps the pinned latchkey version in
    # system/scripts/setup_system.sh and touches .mngr/settings.toml, local left both
    # untouched. They come in as a clean pull, but must still surface under the
    # provisioner reveal class (not shared_runtime/other) so the flow re-runs the
    # provisioner or flags a rebuild rather than silently dropping the new pin.
    result = update_classification.classify_merge(
        ["system/scripts/setup_system.sh", ".mngr/settings.toml"], []
    )
    assert result.reveal_classes_pulled_in == [update_classification.CLASS_PROVISIONER]
    assert [entry["reveal_class"] for entry in result.pulled_in] == [
        update_classification.CLASS_PROVISIONER,
        update_classification.CLASS_PROVISIONER,
    ]


def test_classify_merge_reports_no_merge_work_on_a_pure_clean_pull() -> None:
    # No file diverged on both sides: everything arrives exactly as upstream
    # shipped it, so the mechanical half of the review-gate rule clears. Local
    # changes to files upstream did NOT touch do not flip it -- they are not
    # part of the merge at all.
    result = update_classification.classify_merge(
        ["system/scripts/forward_port.py", "system/supervisord.conf"],
        ["PURPOSE.md", "system/apps/my_app/server.py"],
    )
    assert result.merged == []
    assert result.has_merge_work is False


def test_classify_merge_empty() -> None:
    result = update_classification.classify_merge([], [])
    assert result.merged == []
    assert result.pulled_in == []
    assert result.projects_to_validate == []
    assert result.has_merge_work is False


def test_classify_merge_reports_the_local_footprint_beyond_docs() -> None:
    # The impact analysis exists to find user-created consumers of what the
    # update changed. The footprint is every local change outside the docs
    # class, whether upstream also touched the file (merged) or not (local
    # only); docs/VERSION_HISTORY.md, which every apply rewrites, and other
    # prose never make one.
    result = update_classification.classify_merge(
        ["system/scripts/forward_port.py"],
        ["docs/VERSION_HISTORY.md", "PURPOSE.md", "system/apps/my_app/server.py"],
    )
    assert [entry["path"] for entry in result.local_only] == [
        "PURPOSE.md",
        "docs/VERSION_HISTORY.md",
        "system/apps/my_app/server.py",
    ]
    assert [entry["disposition"] for entry in result.local_only] == ["local_only"] * 3
    assert result.has_local_footprint is True

    docs_only = update_classification.classify_merge(
        ["system/scripts/forward_port.py"], ["docs/VERSION_HISTORY.md", "PURPOSE.md"]
    )
    assert docs_only.has_local_footprint is False

    # A file that diverged on both sides is local content too, even though it
    # is not in the local-only list.
    merged_code = update_classification.classify_merge(
        ["system/scripts/forward_port.py"], ["system/scripts/forward_port.py"]
    )
    assert merged_code.local_only == []
    assert merged_code.has_local_footprint is True


def test_classify_merge_cli_reads_the_local_footprint_from_git(
    tmp_path, capsys
) -> None:
    # The footprint is read off the local side of the diff -- the same set the
    # command splits the upstream set against. A workspace whose only commits
    # since the base add an app and rewrite the version history must report
    # that app as its footprint.
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def _write(rel: str, text: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    _git("init", "-q")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    _write("docs/VERSION_HISTORY.md", "base\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "base")
    _git("checkout", "-q", "-b", "upstream-line")
    _write("system/scripts/forward_port.py", "upstream change\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "upstream")
    _git("tag", "target")
    _git("checkout", "-q", "-")
    _write("docs/VERSION_HISTORY.md", "base\nupdated to a release\n")
    _write("system/apps/my_app/server.py", "print('mine')\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "local work")

    code = update_self.main(
        ["classify-merge", "--target", "target", "--repo-root", str(tmp_path)]
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert [entry["path"] for entry in result["pulled_in"]] == [
        "system/scripts/forward_port.py"
    ]
    assert [entry["path"] for entry in result["local_only"]] == [
        "docs/VERSION_HISTORY.md",
        "system/apps/my_app/server.py",
    ]
    assert result["has_merge_work"] is False
    assert result["has_local_footprint"] is True


# CLI wiring


def test_repo_root_flag_accepted_before_and_after_subcommand(tmp_path, capsys) -> None:
    # `--repo-root` must work both before and after the subcommand. Each
    # ordering has broken in its own way: a value after the subcommand errored
    # when the option lived only on the top parser, and a value *before* it was
    # silently clobbered back to cwd by the subparser's default on
    # Python < 3.13 (bpo-9351). Asserting on the resolved tag (which only
    # exists in the tmp repo) catches both -- a clobber would resolve against
    # the real repo and either fail or print a different ref.
    #
    # The tag has to sit on an *unmerged* line: a tag on HEAD is a target the
    # workspace already has, which resolve-target refuses, and this test is about
    # the flag plumbing rather than that refusal.
    _init_workspace_repo(tmp_path, merged_tags=(), unmerged_tags=("minds-v0.1.0",))

    # ``--ceiling`` names the tag in the tmp repo, so this test stays about the
    # ``--repo-root`` plumbing and never reaches for the app.
    for argv in (
        [
            "resolve-target",
            "--local-tags",
            "--ceiling",
            "minds-v0.1.0",
            "--repo-root",
            str(tmp_path),
        ],
        [
            "--repo-root",
            str(tmp_path),
            "resolve-target",
            "--local-tags",
            "--ceiling",
            "minds-v0.1.0",
        ],
    ):
        assert update_self.main(argv) == 0, argv
        assert '"minds-v0.1.0"' in capsys.readouterr().out, argv


def test_retired_names_lists_removed_commands_and_removed_or_renamed_skills(
    tmp_path, capsys
) -> None:
    # A user's skill or routine calls the template by name, and nothing fails until it next
    # runs. So the worker searches the user's creations for every name a release retires,
    # and this is where it gets the names the tree itself declares.
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def _write(rel: str, text: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def _scripts(**scripts: str) -> str:
        lines = [
            f'{name.replace("_", "-")} = "{target}"' for name, target in scripts.items()
        ]
        return '[project]\nname = "p"\n\n[project.scripts]\n' + "\n".join(lines) + "\n"

    usage = "".join(f"usage line {index}\n" for index in range(40))
    _git("init", "-q")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    _write(
        "system/apps/screen/pyproject.toml",
        _scripts(
            agentic_browser_fleet="screen.fleet:main", screen="screen.service:main"
        ),
    )
    _write(
        "system/libs/tools/pyproject.toml",
        _scripts(old_tool="tools.old:main", moved_tool="tools.moved:main"),
    )
    _write("system/vendor/broken/pyproject.toml", "[project\n")
    _write(".agents/skills/agentic-browser-fleet/SKILL.md", "drive a browser\n")
    _write(".agents/skills/agentic-browser-fleet/references/usage.md", usage)
    _write(".agents/skills/dealing-with-the-unexpected/SKILL.md", "what to do\n")
    _write(".agents/skills/kept/SKILL.md", "kept\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "base")
    _git("tag", "base")

    # The command and its skill are renamed (the skill's SKILL.md rewritten on the way, so
    # only its reference traces the move), one command and one skill are dropped, and one
    # command moves to another project, which retires nothing.
    _write(
        "system/apps/screen/pyproject.toml",
        _scripts(browser="screen.fleet:main", screen="screen.service:main"),
    )
    _write("system/libs/tools/pyproject.toml", '[project]\nname = "p"\n')
    _write("system/libs/other/pyproject.toml", _scripts(moved_tool="other.moved:main"))
    _git("rm", "-r", "-q", ".agents/skills/agentic-browser-fleet")
    _git("rm", "-r", "-q", ".agents/skills/dealing-with-the-unexpected")
    _write(".agents/skills/use-browser/SKILL.md", "a new document entirely\n" * 20)
    _write(".agents/skills/use-browser/references/usage.md", usage)
    _write(".agents/skills/brand-new/SKILL.md", "new\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "target")
    _git("tag", "target")

    expected = {
        "removed_entry_points": [
            {
                "name": "agentic-browser-fleet",
                "pyproject": "system/apps/screen/pyproject.toml",
                "target": "screen.fleet:main",
                "same_target": ["browser"],
            },
            {
                "name": "old-tool",
                "pyproject": "system/libs/tools/pyproject.toml",
                "target": "tools.old:main",
                "same_target": [],
            },
        ],
        "removed_skills": ["dealing-with-the-unexpected"],
        "renamed_skills": [{"from": "agentic-browser-fleet", "to": "use-browser"}],
        "unreadable_pyprojects": ["system/vendor/broken/pyproject.toml"],
    }
    # From the root and from a subdirectory: a git path is otherwise relative to the cwd.
    for repo_root in (tmp_path, tmp_path / "system" / "apps" / "screen"):
        assert (
            update_self.main(
                [
                    "retired-names",
                    "--base",
                    "base",
                    "--target",
                    "target",
                    "--repo-root",
                    str(repo_root),
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out) == expected
    _git("diff", "--quiet")
    _git("diff", "--cached", "--quiet")


def test_classify_merge_refuses_a_local_that_already_contains_the_target(
    tmp_path, capsys
) -> None:
    # After the worker adds any commit on top of its merge, the guide's
    # `--local HEAD^1` re-run points at the merge commit itself -- which
    # contains the target, so the merge base collapses to the target and the
    # classification silently prints empty over a real merge (this reported
    # zero changed files over an 818-file merge in a real incident). That
    # degenerate invocation must be a loud error, not an empty answer.
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def _write(rel: str, text: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    _git("init", "-q")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    _write("shared.txt", "base\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "base")
    _git("checkout", "-q", "-b", "upstream-line")
    _write("upstream.txt", "upstream change\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "upstream")
    _git("tag", "target")
    _git("checkout", "-q", "-")
    _git("merge", "-q", "--no-ff", "--no-edit", "target")
    _write("extra.txt", "worker follow-up\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "follow-up")

    # HEAD^1 is now the merge commit, which contains the target: refused.
    code = update_self.main(
        [
            "classify-merge",
            "--local",
            "HEAD^1",
            "--target",
            "target",
            "--repo-root",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "already contains --target" in captured.err
    assert "first parent" in captured.err
    assert captured.out == ""

    # The correct invocation -- the merge commit's own first parent -- still
    # answers, and sees the upstream change.
    code = update_self.main(
        [
            "classify-merge",
            "--local",
            "HEAD^^1",
            "--target",
            "target",
            "--repo-root",
            str(tmp_path),
        ]
    )
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert [entry["path"] for entry in result["pulled_in"]] == ["upstream.txt"]


# footprint-ranges


def test_footprint_ranges_hold_after_a_commit_on_top_of_the_merge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The worker may commit a fix after its merge and rerun the footprint
    # block; the ranges must still split the workspace's own change from the
    # update's, where HEAD^1 would then name the merge itself.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    merge = _head_sha(history.repo)
    history.commit("system/apps/mine/app.toml", "worker fix")

    ranges = history.footprint_ranges("minds-v1", capsys)

    assert ranges["merge"] == merge
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py"
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt"
    ]


def test_footprint_ranges_hold_after_a_catch_up_merge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Another chat commits while the worker runs, and the worker merges the moved
    # HEAD into its branch (the worker guide's catch-up). The ranges still anchor
    # on the update's merge: the incoming commit is neither the workspace's
    # pre-update content nor part of the update.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    _git_in(history.repo, "checkout", "-q", "-b", "mngr/update-self")
    history.land("minds-v1")
    merge = _head_sha(history.repo)
    _git_in(history.repo, "checkout", "-q", history.local)
    moved_head = history.commit("system/apps/other/app.py", "another chat's work")
    _git_in(history.repo, "checkout", "-q", "mngr/update-self")
    history.land(
        moved_head, subject="Catch up to the workspace's latest work (moved head)"
    )

    ranges = history.footprint_ranges("minds-v1", capsys)

    assert ranges["merge"] == merge
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py"
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt"
    ]


def test_footprint_ranges_on_a_retry_whose_target_moved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The worker reverts the rollback before merging the newer release, so the
    # merge's first parent already carries v1. The live workspace runs the
    # rolled-back tree, so the update is v1 and v2 together, and the local side
    # is still only the workspace's own file.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    rollback = history.roll_back("minds-v1")
    history.release("minds-v2")
    history.revert(rollback)
    history.land("minds-v2")

    ranges = history.footprint_ranges("minds-v2", capsys)

    assert ranges["update_base"] == rollback
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py"
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt",
        "minds-v2.txt",
    ]


def test_footprint_ranges_on_a_retry_of_the_same_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Reverting the rollback already brings v1 back, so there is no new merge:
    # the landed attempt's merge is the anchor, the revert is the update, and
    # a local commit made after the rollback counts as the workspace's own.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    rollback = history.roll_back("minds-v1")
    history.commit("system/apps/later/app.py", "local work after the rollback")
    revert = history.revert(rollback)

    ranges = history.footprint_ranges("minds-v1", capsys)

    assert ranges["update_ref"] == revert
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/later/app.py",
        "system/apps/mine/app.py",
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt"
    ]


def test_footprint_ranges_on_a_same_target_retry_after_a_moved_target_retry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # v1 landed and was rolled back, the retry to v2 landed and was rolled back
    # too, and this pass retries v2. The landed v2 merge sits on the revert of
    # the v1 rollback, so its ancestry carries v1, but the live tree was put
    # back to the workspace's own tree from before both attempts: v1 is update,
    # not the workspace's own change.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    first_rollback = history.roll_back("minds-v1")
    history.release("minds-v2")
    history.revert(first_rollback)
    history.land("minds-v2")
    history.revert(history.roll_back("minds-v2", restore_to=first_rollback))

    ranges = history.footprint_ranges("minds-v2", capsys)

    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py"
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt",
        "minds-v2.txt",
    ]


# Whether the workspace committed on top of v1's rollback before v2 landed over it.
_IS_WORKED_ON_AFTER_THE_ROLLBACK = pytest.mark.parametrize(
    "is_worked_on_after_the_rollback", [False, True], ids=["on-rollback", "worked-on"]
)


def _own_files(is_worked_on_after_the_rollback: bool) -> list[str]:
    """The workspace's own files in :func:`_land_v2_over_v1s_rollback_and_roll_it_back`."""
    later = ["system/apps/later/app.py"] if is_worked_on_after_the_rollback else []
    return [*later, "system/apps/mine/app.py"]


def _land_v2_over_v1s_rollback_and_roll_it_back(
    history: _UpdateHistory, is_worked_on_after_the_rollback: bool
) -> str:
    """v1 landed and was rolled back, then a pass whose guide predated the revert step
    landed v2 over that rollback (or over the workspace's own commit on top of it) and
    v2 was rolled back too, leaving both rollbacks for the next pass to revert. Return
    v2's rollback: the tree the live workspace runs."""
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    history.roll_back("minds-v1")
    if is_worked_on_after_the_rollback:
        history.commit("system/apps/later/app.py", "local work after the rollback")
    history.release("minds-v2")
    history.land("minds-v2")
    return history.roll_back("minds-v2")


@_IS_WORKED_ON_AFTER_THE_ROLLBACK
def test_footprint_ranges_on_a_pass_that_reverted_several_rollbacks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    is_worked_on_after_the_rollback: bool,
) -> None:
    history = _UpdateHistory(tmp_path)
    live = _land_v2_over_v1s_rollback_and_roll_it_back(
        history, is_worked_on_after_the_rollback
    )
    history.release("minds-v3")
    for rollback in history.pending_rollbacks("minds-v3", capsys):
        history.revert(rollback)
    history.land("minds-v3")

    ranges = history.footprint_ranges("minds-v3", capsys)

    assert ranges["update_base"] == live
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == _own_files(
        is_worked_on_after_the_rollback
    )
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt",
        "minds-v2.txt",
        "minds-v3.txt",
    ]


@_IS_WORKED_ON_AFTER_THE_ROLLBACK
def test_footprint_ranges_on_a_same_target_retry_that_reverted_several_rollbacks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    is_worked_on_after_the_rollback: bool,
) -> None:
    # The landed v2 merge sits on v1's rollback (or on a local commit over it), not
    # on a revert of it, and the workspace's own tree is still the one from before v1.
    history = _UpdateHistory(tmp_path)
    live = _land_v2_over_v1s_rollback_and_roll_it_back(
        history, is_worked_on_after_the_rollback
    )
    for rollback in history.pending_rollbacks("minds-v2", capsys):
        history.revert(rollback)

    ranges = history.footprint_ranges("minds-v2", capsys)

    assert ranges["update_base"] == live
    assert ranges["update_ref"] == _head_sha(history.repo)
    assert history.changed(ranges["local_base"], ranges["local_ref"]) == _own_files(
        is_worked_on_after_the_rollback
    )
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt",
        "minds-v2.txt",
    ]


def test_footprint_ranges_on_a_retry_over_a_rollback_whose_revert_was_reverted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Reverting v1's rollback's revert put the rollback back in force, so the v2
    # merge was made on top of the rolled-back v1 attempt, and the chain of attempts
    # starts at v1's merge.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    history.revert(history.revert(history.roll_back("minds-v1")))
    live = _head_sha(history.repo)
    history.release("minds-v2")
    for rollback in history.pending_rollbacks("minds-v2", capsys):
        history.revert(rollback)
    history.land("minds-v2")
    history.revert(history.roll_back("minds-v2", restore_to=live))

    ranges = history.footprint_ranges("minds-v2", capsys)

    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py"
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v1.txt",
        "minds-v2.txt",
    ]


@pytest.mark.parametrize("is_retry", [False, True], ids=["first-pass", "retry"])
def test_footprint_ranges_count_a_restored_app_change_as_the_workspaces_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], is_retry: bool
) -> None:
    # The user took an app change back and then restored it. The restoring revert
    # carries the same subject as a revert of an update's rollback, but what it put
    # back is the workspace's own change, not the update's; on a retry of v2 it is
    # also where the chain of attempts starts, not a step back to v1's merge.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.commit("system/apps/mine/app.py", "local work")
    history.land("minds-v1")
    history.commit("system/apps/mine/view.py", "app change")
    history.revert(history.roll_back(None))
    history.release("minds-v2")
    history.land("minds-v2")
    if is_retry:
        history.revert(history.roll_back("minds-v2"))

    ranges = history.footprint_ranges("minds-v2", capsys)

    assert history.changed(ranges["local_base"], ranges["local_ref"]) == [
        "system/apps/mine/app.py",
        "system/apps/mine/view.py",
    ]
    assert history.changed(ranges["update_base"], ranges["update_ref"]) == [
        "minds-v2.txt"
    ]


def test_footprint_ranges_refuses_an_earlier_updates_merge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A workspace updated before carries older merges under the same subject;
    # without this pass's merge the ranges would silently describe that one.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    history.release("minds-v2")

    code = update_self.main(
        ["footprint-ranges", "--target", "minds-v2", "--repo-root", str(history.repo)]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "does not merge minds-v2" in captured.err
    assert captured.out == ""


# bootstrap-skill


def _init_repo_with_skill(root: Path, skill_body: str) -> None:
    """Init a git repo at ``root`` carrying the update-self skill, tagged v1."""

    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    root.mkdir(parents=True, exist_ok=True)
    _git("init", "-q")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    skill_dir = root / update_self.SKILL_DIR_REL
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(skill_body, encoding="utf-8")
    (skill_dir / "scripts" / "update_self.py").write_text("# v1\n", encoding="utf-8")
    _git("add", "-A")
    _git("commit", "-q", "-m", "add skill")
    _git("tag", "minds-v1.0.0")


def test_bootstrap_skill_extracts_tag_copy_and_flags_difference(
    tmp_path, capsys
) -> None:
    # The tag carries the "original" skill; local then edits SKILL.md, so the
    # bootstrap must extract the *tag's* copy (unchanged body) and report that it
    # differs from the drifted local copy.
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="ORIGINAL FLOW\n")
    (repo / update_self.SKILL_DIR_REL / "SKILL.md").write_text(
        "LOCALLY EDITED FLOW\n", encoding="utf-8"
    )

    dest = tmp_path / "staging"
    assert (
        update_self.main(
            [
                "bootstrap-skill",
                "--ref",
                "minds-v1.0.0",
                "--dest",
                str(dest),
                "--repo-root",
                str(repo),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["differs"] is True
    assert payload["ref"] == "minds-v1.0.0"
    staged_skill = Path(payload["skill_dir"])
    # The staged copy is the tag's content, not the drifted local edit.
    assert staged_skill.joinpath("SKILL.md").read_text() == "ORIGINAL FLOW\n"


def test_bootstrap_skill_reports_no_difference_when_local_matches_tag(
    tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="STABLE FLOW\n")

    dest = tmp_path / "staging"
    assert (
        update_self.main(
            [
                "bootstrap-skill",
                "--ref",
                "minds-v1.0.0",
                "--dest",
                str(dest),
                "--repo-root",
                str(repo),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["differs"] is False
    # Even when identical, the fixed path is left populated with a runnable copy --
    # the flow always dispatches from it, so it must never be empty.
    staged_skill = Path(payload["skill_dir"])
    assert staged_skill == dest / update_self.SKILL_DIR_REL
    assert staged_skill.joinpath("SKILL.md").read_text() == "STABLE FLOW\n"


def test_bootstrap_skill_ignores_untracked_build_artifacts(tmp_path, capsys) -> None:
    # Importing the package drops __pycache__/*.pyc into the skill's python/update_self_skill/.
    # Those are untracked, so `git diff` ignores them and they must not register as a
    # spurious difference -- otherwise the "identical -> stay on the local flow"
    # branch would be dead in every real checkout (where the package has been
    # imported at least once).
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="STABLE FLOW\n")
    pycache = (
        repo
        / update_self.SKILL_DIR_REL
        / "python"
        / "update_self_skill"
        / "__pycache__"
    )
    pycache.mkdir(parents=True)
    (pycache / "update_self.cpython-313.pyc").write_bytes(b"\x00compiled\x00")

    assert (
        update_self.main(
            [
                "bootstrap-skill",
                "--ref",
                "minds-v1.0.0",
                "--dest",
                str(tmp_path / "staging"),
                "--repo-root",
                str(repo),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["differs"] is False


def test_bootstrap_skill_stages_local_copy_when_ref_predates_skill(
    tmp_path, capsys
) -> None:
    # A ref with no update-self skill at all has no target copy to hand off to, so
    # the command stages the *local* copy at the fixed path (the flow always runs
    # from that one path) and reports differs=False so the caller stays on the
    # local flow.
    repo = tmp_path / "repo"

    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    # Tag an empty root commit that predates the skill dir, then add the skill to
    # the working tree -- so `minds-v0.0.1` has no skill but the local copy does.
    repo.mkdir()
    _git("init", "-q")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "test")
    _git("commit", "--allow-empty", "-q", "-m", "root")
    _git("tag", "minds-v0.0.1")
    skill_dir = repo / update_self.SKILL_DIR_REL
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("LOCAL FLOW\n", encoding="utf-8")
    (skill_dir / "scripts" / "update_self.py").write_text("# local\n", encoding="utf-8")

    dest = tmp_path / "staging"
    assert (
        update_self.main(
            [
                "bootstrap-skill",
                "--ref",
                "minds-v0.0.1",
                "--dest",
                str(dest),
                "--repo-root",
                str(repo),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["differs"] is False
    staged_skill = Path(payload["skill_dir"])
    assert staged_skill == dest / update_self.SKILL_DIR_REL
    # The staged copy is the local working-tree flow, present and runnable.
    assert staged_skill.joinpath("SKILL.md").read_text() == "LOCAL FLOW\n"
    assert staged_skill.joinpath("scripts", "update_self.py").exists()


def _commit_prose_paths(root: Path, marker: str) -> None:
    """Write one file under each staged prose path, plus one outside them, and commit."""
    for path in update_self.STAGED_PROSE_PATHS:
        (root / path).mkdir(parents=True, exist_ok=True)
        (root / path / "note.md").write_text(f"{marker} {path}\n", encoding="utf-8")
    other = root / ".agents" / "skills" / "launch-task" / "SKILL.md"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text(f"{marker} not staged\n", encoding="utf-8")
    for args in (["add", "-A"], ["commit", "-q", "-m", f"prose {marker}"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _stage_shared_prose(repo: Path, dest: Path, ref: str) -> int:
    return update_self.main(
        [
            "stage-shared-prose",
            "--ref",
            ref,
            "--dest",
            str(dest),
            "--repo-root",
            str(repo),
        ]
    )


def test_stage_shared_prose_stages_the_refs_copies_beside_the_staged_skill(
    tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="FLOW\n")
    _commit_prose_paths(repo, "TARGET")
    subprocess.run(["git", "tag", "minds-v2.0.0"], cwd=repo, check=True)
    # The workspace's own tree is on something else: an edit the target does not have.
    for path in update_self.STAGED_PROSE_PATHS:
        (repo / path / "note.md").write_text("WORKSPACE\n", encoding="utf-8")
        (repo / path / "workspace-only.md").write_text("WORKSPACE\n", encoding="utf-8")

    dest = tmp_path / "staging"
    bootstrap = ["bootstrap-skill", "--ref", "minds-v2.0.0", "--dest", str(dest)]
    assert update_self.main([*bootstrap, "--repo-root", str(repo)]) == 0
    # A file an earlier staging left behind must not survive the next one.
    stale = dest / update_self.STAGED_PROSE_PATHS[0] / "from-an-earlier-staging.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("STALE\n", encoding="utf-8")
    capsys.readouterr()

    assert _stage_shared_prose(repo, dest, "minds-v2.0.0") == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "ref"
    assert payload["paths"] == list(update_self.STAGED_PROSE_PATHS)
    for path in update_self.STAGED_PROSE_PATHS:
        assert (dest / path / "note.md").read_text() == f"TARGET {path}\n"
        assert not (dest / path / "workspace-only.md").exists()
    assert not stale.exists()
    assert not (dest / ".agents" / "skills" / "launch-task" / "SKILL.md").exists()
    assert (dest / update_self.SKILL_DIR_REL / "SKILL.md").read_text() == "FLOW\n"


def test_stage_shared_prose_stages_local_copies_when_the_ref_predates_the_skill(
    tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "test"],
        ["commit", "--allow-empty", "-q", "-m", "root"],
        ["tag", "minds-v0.0.1"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (repo / update_self.SKILL_DIR_REL).mkdir(parents=True)
    _commit_prose_paths(repo, "LOCAL")
    cache = repo / update_self.STAGED_PROSE_PATHS[0] / "__pycache__"
    cache.mkdir()
    (cache / "stale.pyc").write_bytes(b"")

    dest = tmp_path / "staging"
    assert _stage_shared_prose(repo, dest, "minds-v0.0.1") == 0

    assert json.loads(capsys.readouterr().out)["source"] == "local"
    for path in update_self.STAGED_PROSE_PATHS:
        assert (dest / path / "note.md").read_text() == f"LOCAL {path}\n"
    assert not (dest / update_self.STAGED_PROSE_PATHS[0] / "__pycache__").exists()


def test_stage_shared_prose_refuses_a_ref_missing_a_path_and_stages_nothing(
    tmp_path, capsys
) -> None:
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="FLOW\n")
    _commit_prose_paths(repo, "LOCAL")
    dest = tmp_path / "staging"

    # minds-v1.0.0 has the skill but none of the prose paths.
    assert _stage_shared_prose(repo, dest, "minds-v1.0.0") == 1

    error = capsys.readouterr().err
    assert "minds-v1.0.0 has no" in error
    assert update_self.STAGED_PROSE_PATHS[0] in error
    assert not dest.exists()
    assert _stage_shared_prose(repo, dest, "no-such-ref") == 1
    assert "does not name a commit" in capsys.readouterr().err


def test_bootstrap_skill_refuses_a_ref_that_does_not_resolve(tmp_path, capsys) -> None:
    # Staging the local copy here would report ``differs: false`` and the lead
    # would follow its own, older flow for a target it never looked at.
    repo = tmp_path / "repo"
    _init_repo_with_skill(repo, skill_body="LOCAL FLOW\n")
    staging = tmp_path / "staging"

    code = update_self.main(
        [
            "bootstrap-skill",
            "--ref",
            "electric-husky",
            "--dest",
            str(staging),
            "--repo-root",
            str(repo),
        ]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert not staging.exists()
    assert captured.err.startswith("error: ")
    assert "electric-husky" in captured.err
    assert "Traceback" not in captured.err


# a prerelease ceiling


def test_parse_version_orders_prereleases_semver_style() -> None:
    below = update_target.parse_version("minds-v0.4.0-rc1")
    above = update_target.parse_version("minds-v0.4.0")
    assert below is not None and above is not None
    # A prerelease sorts below the release it precedes.
    assert below < above
    # Numeric identifiers compare numerically, not lexically: rc.10 follows rc.2.
    rc2 = update_target.parse_version("minds-v0.4.0-rc.2")
    rc10 = update_target.parse_version("minds-v0.4.0-rc.10")
    assert rc2 is not None and rc10 is not None
    assert rc2 < rc10
    # A branch or bare commit has no version at all, and stays uncomparable.
    assert update_target.parse_version("main") is None
    assert update_target.parse_version("abc1234") is None


# SKILL.md task-file template cross-version contract


def _reference(name: str) -> str:
    """One of the skill's reference files, which each step of SKILL.md names."""
    return (_SKILL_DIR / "references" / name).read_text(encoding="utf-8")


def test_skill_md_task_template_carries_the_lead_agent_and_report_fields() -> None:
    """The task-file heredoc Step 3b writes must keep `lead_agent` and `finish_report_path`.

    This prose is executed cross-version: an OLDER workspace's lead follows
    this (staged, target-version) prose but launches with its own, possibly
    pre-lead-agent-stamping `create_worker.py` -- so the template itself is the
    only thing that gives the worker a report address there. Removing either
    line reintroduces the v0.3.11 -> v0.3.16 failure where the worker finished
    but could never deliver its report and the lead waited out the full
    timeout in silence. The address is the lead's agent id, which a rename of
    its chat does not change; its name would.
    """
    assert "references/launching-the-worker.md" in _skill_section("### 3b. Launch")
    prose = [
        path.read_text(encoding="utf-8")
        for path in (
            _SKILL_DIR / "SKILL.md",
            *sorted((_SKILL_DIR / "references").rglob("*.md")),
        )
    ]
    # One template in the whole skill, and it is the one the launch step follows.
    [launching] = [text for text in prose if "cat << FRONTMATTER_EOF" in text]
    assert launching == _reference("launching-the-worker.md")
    start = launching.index("cat << FRONTMATTER_EOF")
    end = launching.index("FRONTMATTER_EOF", start + len("cat << FRONTMATTER_EOF"))
    frontmatter_template = launching[start:end]
    assert "lead_agent: $MNGR_AGENT_ID" in frontmatter_template
    assert "finish_report_path: " in frontmatter_template


def test_the_staged_skill_copy_can_actually_run_on_its_own(tmp_path: Path) -> None:
    """From Step 3 the apply runs out of a `git archive` of this skill directory.

    Nothing outside `.agents/skills/update-self/` is in that archive, so a
    module here that reaches out of the skill dir at import time -- for a shared
    helper under `.agents/shared/`, say -- leaves every staged subcommand dying
    before it parses argv. That breaks the apply for exactly the workspaces
    updating INTO the release that introduces it, and the rest of this file
    cannot see it: these tests import the in-tree copy, where the neighbour
    exists. So stage it for real and run it.

    Laid down from `git ls-files` rather than `git archive HEAD`, so this reads
    the tree you are editing: the archive would only ever show the last commit,
    and an import that reaches outside the skill dir is worth catching before
    it is committed. Restricting to tracked files keeps the archive's other
    property -- an untracked neighbour is not there to be imported either.

    Run with no site-packages (`-S -s`), as the workspace's system `python3` runs
    it: the venv's editable install of `update_self_skill` would otherwise stand in
    for a staged package the entry stub fails to find beside it.
    """
    skill_dir_rel = Path(update_self.SKILL_DIR_REL)
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", str(skill_dir_rel)],
        cwd=_WORKSPACE_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")

    staged = tmp_path / "skill-at-target"
    for relative in filter(None, tracked):
        destination = staged / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_WORKSPACE_ROOT / relative, destination)
    entry = staged / skill_dir_rel / "scripts/update_self.py"
    assert entry.is_file(), "the staged copy has no entry point"

    completed = subprocess.run(
        [sys.executable, "-S", "-s", str(entry), "--help"],
        cwd=staged,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


def test_skill_md_runs_its_scripts_from_the_staged_copy_below_step_3() -> None:
    """Every ``update_self.py`` invocation from Step 3 on must use the staged copy.

    From Step 3 the lead follows the staged target-version prose, but a relative
    ``.agents/skills/update-self/scripts/update_self.py`` resolves to the
    *workspace's own* copy, which is whatever release the workspace is still
    on. For the ``run-status`` writes (delegate, hold, resume, verdict) that
    copy may predate the subcommand entirely, so a local-path invocation fails
    exactly on the first update into the release that ships it -- the runs
    those records exist for. Only Step 1's ``run-status start`` runs before
    anything is staged and stays local; the verdict for a system Python too old
    to run the staged copy at all is printed by that copy, not written here.
    """
    skill_dir = _SKILL_DIR
    skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    below_step_3 = skill_md[skill_md.index("## 3. Dispatch the worker") :]
    # The references are all read after the handoff, so every invocation in
    # them is held to the same rule.
    prose = [below_step_3] + [
        path.read_text(encoding="utf-8")
        for path in sorted((skill_dir / "references").rglob("*.md"))
    ]
    invocations = [
        line
        for text in prose
        for line in text.replace("\\\n", " ").splitlines()
        # A command inside a numbered step is indented with it.
        if line.lstrip().startswith("python3 ") and "update_self.py" in line
    ]
    # The commands this guard exists for; without them it is vacuous.
    assert any("run-status delegate" in line for line in invocations)
    assert any("run-status verdict" in line for line in invocations)
    assert any("update_self.py apply" in line for line in invocations)
    staged = "data/.tasks/update-self/skill-at-target/.agents/skills/update-self/scripts/update_self.py"
    assert [line for line in invocations if staged not in line] == []


_AGENTS_MARKDOWN_PATH = re.compile(r"[\w./-]*\.agents/[\w./-]+\.md")


def test_prose_outside_the_skill_is_read_from_the_staged_copy_after_the_hand_off() -> (
    None
):
    """From Step 3 on, a markdown path outside the skill's directory names the staged copy.

    A bare ``.agents/shared/...`` path is the workspace's own file, which may predate the
    flow following it; and a staged path ``stage-shared-prose`` does not stage names nothing.
    """
    skill_md = (_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    prose = {
        "SKILL.md": skill_md[skill_md.index("## 3. Dispatch the worker") :],
        **{
            path.relative_to(_SKILL_DIR).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted((_SKILL_DIR / "references").rglob("*.md"))
        },
    }
    staged_prefix = f"{update_self.STAGING_DIR_REL}/"
    repo_root = _SKILL_DIR.parents[2]
    outside: list[tuple[str, str]] = []
    for name, text in prose.items():
        for path in _AGENTS_MARKDOWN_PATH.findall(text):
            if update_self.SKILL_DIR_REL not in path:
                outside.append((name, path))
    assert outside, "the scan found no path outside the skill, so it checks nothing"

    assert [found for found in outside if not found[1].startswith(staged_prefix)] == []
    assert [
        (name, path)
        for name, path in outside
        if not any(
            path.removeprefix(staged_prefix).startswith(f"{staged}/")
            for staged in update_self.STAGED_PROSE_PATHS
        )
        or not (repo_root / path.removeprefix(staged_prefix)).is_file()
    ] == []


_FENCED_BLOCK = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)


def _skill_section(heading: str) -> str:
    """One ``##``/``###`` section of SKILL.md."""
    return _section((_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"), heading)


def _section(text: str, heading: str) -> str:
    """One ``##``/``###`` section of a markdown file, up to the next heading of the same or a
    higher level.

    Lines inside fenced blocks are never headings: a bash comment starts with ``#`` too.
    """
    lines = text.splitlines()
    level = len(heading.split(" ", 1)[0])
    start = next(index for index, line in enumerate(lines) if line.startswith(heading))
    is_fenced = False
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.lstrip().startswith("```"):
            is_fenced = not is_fenced
            continue
        hashes = len(line) - len(line.lstrip("#"))
        if not is_fenced and 0 < hashes <= level and line[hashes : hashes + 1] == " ":
            return "\n".join(lines[start:index])
    return "\n".join(lines[start:])


def _fenced_commands(text: str) -> list[str]:
    """Every command line in the fenced blocks, continuation lines joined."""
    return [
        line.strip()
        for block in _FENCED_BLOCK.findall(text)
        for line in block.replace("\\\n", " ").splitlines()
        if line.strip()
    ]


def _first_index(commands: list[str], needle: str) -> int:
    matches = [index for index, command in enumerate(commands) if needle in command]
    assert matches, f"no fenced command runs {needle!r}"
    return matches[0]


def test_every_update_self_invocation_in_the_prose_is_one_the_script_takes() -> None:
    """The prose and the script move together: a subcommand or flag the prose reaches for that the
    parser does not know fails exactly when an agent follows it. Every fenced ``update_self.py`` call
    in any skill's prose (update-app's critical-app go-live lands through this apply too) is parsed
    as written, with an unset pin expanding to nothing."""
    prose = sorted((_WORKSPACE_ROOT / ".agents").rglob("*.md"))
    parser = update_self.build_parser()
    parsed = 0
    for path in prose:
        for command in _fenced_commands(path.read_text(encoding="utf-8")):
            if "update_self.py " not in command:
                continue
            unpinned = re.sub(r"\$\{\w+:\+[^}]*\}", "", command)
            words = shlex.split(
                re.sub(r"<[^<>]*>", "PLACEHOLDER", unpinned), comments=True
            )
            argv = words[
                next(
                    i for i, word in enumerate(words) if word.endswith("update_self.py")
                )
                + 1 :
            ]
            for index, word in enumerate(argv):
                if word in (">", "||", "&&", "|", ";"):
                    argv = argv[:index]
                    break
            try:
                parser.parse_args(argv)
            except SystemExit as exc:
                raise AssertionError(
                    f"{path.relative_to(_WORKSPACE_ROOT)}: `{command}` does not parse"
                ) from exc
            parsed += 1
    assert parsed >= 10, (
        "the prose no longer runs update_self.py; this guard is vacuous"
    )


def _release_repos(tmp_path: Path) -> Path:
    """An upstream carrying three releases, and a workspace made from the first with work of its own."""
    upstream = tmp_path / "upstream"
    _git_in(tmp_path, "init", "-q", "-b", "main", str(upstream))
    for tag in ("minds-v0.1.0", "minds-v0.2.0", "minds-v0.3.0"):
        _git_in(
            upstream,
            "-c",
            "user.email=t@example.com",
            "-c",
            "user.name=t",
            "commit",
            "--allow-empty",
            "-q",
            "-m",
            tag,
        )
        _git_in(upstream, "tag", tag)
    workspace = tmp_path / "workspace"
    _git_in(tmp_path, "clone", "-q", "--no-tags", str(upstream), str(workspace))
    _git_in(workspace, "remote", "rename", "origin", "upstream")
    _git_in(workspace, "reset", "-q", "--hard", "upstream/main~2")
    _git_in(
        workspace,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "--allow-empty",
        "-q",
        "-m",
        "local work",
    )
    for part in ("scripts", "python"):
        shutil.copytree(
            _SKILL_DIR / part,
            workspace / update_self.SKILL_DIR_REL / part,
            ignore=shutil.ignore_patterns("__pycache__", ".venv"),
        )
    return workspace


def _run_step_2(
    workspace: Path, tmp_path: Path, pin: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Step 2's resolve block exactly as SKILL.md has it, with the pin a lead fills in from the message."""
    [block] = [
        block
        for block in _FENCED_BLOCK.findall(_skill_section("## 2. Resolve the target"))
        if "resolve-target" in block
    ]
    for name, value in pin.items():
        assert f'{name}=""' in block, f"Step 2 no longer sets {name}"
        block = block.replace(f'{name}=""', f'{name}="{value}"')
    block = block.replace("/tmp/update-self-target.json", str(tmp_path / "target.json"))
    return subprocess.run(
        ["bash", "-c", block],
        cwd=workspace,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.flaky
def test_step_2_resolves_a_pinned_target_without_a_channel_version(
    tmp_path: Path,
) -> None:
    """A pinned pass takes its ceiling from the message; the same block with no pin takes the release the
    workspace's channel is on, so a workspace that has read none is a fault there, until it has."""
    workspace = _release_repos(tmp_path)

    unpinned = _run_step_2(workspace, tmp_path, {})
    assert unpinned.returncode != 0
    assert "holds no update settings" in unpinned.stderr

    _stage_channel_version(workspace, "minds-v0.2.0")
    followed = _run_step_2(workspace, tmp_path, {})
    assert followed.returncode == 0, followed.stderr
    target = json.loads((tmp_path / "target.json").read_text())
    assert (target["ref"], target["ceiling"]) == ("minds-v0.2.0", "minds-v0.2.0")
    shutil.rmtree(workspace / "data")

    pinned = _run_step_2(workspace, tmp_path, {"PINNED_CEILING": "minds-v0.2.0"})
    assert pinned.returncode == 0, pinned.stderr
    target = json.loads((tmp_path / "target.json").read_text())
    assert (target["ref"], target["ceiling"], target["exceeds_ceiling"]) == (
        "minds-v0.2.0",
        "minds-v0.2.0",
        False,
    )

    # The user's own choice, named by the message's override note, rides beside the ceiling.
    chosen = _run_step_2(
        workspace,
        tmp_path,
        {"PINNED_CEILING": "minds-v0.2.0", "PINNED_OVERRIDE": "minds-v0.3.0"},
    )
    assert chosen.returncode == 0, chosen.stderr
    target = json.loads((tmp_path / "target.json").read_text())
    assert (target["ref"], target["exceeds_ceiling"]) == ("minds-v0.3.0", True)


def test_step_5b_pauses_the_chats_saves_their_work_applies_then_resumes_them() -> None:
    """The apply-time order: chats paused, their uncommitted work saved, the apply, and the chats back."""
    assert "references/applying-the-update.md" in _skill_section(
        "### 5b. Apply the update"
    )
    commands = _fenced_commands(_reference("applying-the-update.md"))
    order = [
        _first_index(commands, "run-status stop-chats"),
        _first_index(commands, "git commit -F /tmp/update-self-wip-message.txt"),
        _first_index(commands, "update_self.py apply"),
        _first_index(commands, "run-status resume-chats"),
    ]
    assert order == sorted(order)
    # The fast-forward check comes before the pause too, so a catch-up for other chats' commits runs
    # while they still work.
    assert (
        _first_index(commands, "git merge-base --is-ancestor HEAD mngr/update-self")
        < order[0]
    )


def test_step_3_asks_the_machine_once_the_target_is_settled_and_before_anything_else() -> (
    None
):
    """The machine is asked for the release's doorway after the ceiling re-check has settled the
    target, and before the pass bridges history, stages prose or launches its worker."""
    step_3 = _skill_section("## 3. Dispatch the worker")
    order = [
        step_3.index('resolve-target --local-tags --override "$REF"'),
        step_3.index("references/asking-the-machine.md"),
        step_3.index('bridge-history --ref "$REF"'),
        step_3.index('stage-shared-prose --ref "$REF"'),
        step_3.index("references/launching-the-worker.md"),
    ]
    assert order == sorted(order)
    assert 'update-machine --ref "$REF"' in " ".join(
        _fenced_commands(_reference("asking-the-machine.md"))
    )
    assert "create_worker.py launch" in " ".join(
        _fenced_commands(_reference("launching-the-worker.md"))
    )


def test_step_4_ends_a_hold_with_a_decision_keeping_the_worker() -> None:
    """A customization the update cannot keep ends the pass: the verdict, the worker stopped and kept,
    and the chats brought back by Step 6's opening, which runs on every terminal path."""
    assert "references/question-gates.md" in _skill_section(
        "## 4. Proxy the `question` gate"
    )
    gates = _reference("question-gates.md")
    hold = _section(gates, "## A hold ends the pass with a decision")
    commands = _fenced_commands(hold)
    verdict = _first_index(commands, "run-status verdict NEEDS_DECISION")
    stop = _first_index(commands, "mngr stop update-self")
    assert verdict < stop
    # The hold's own report is consumed, so the re-land's re-armed poll waits for the reply. A
    # launcher that left it in place is an older workspace's, so the command is in that reference,
    # and the hold sends the lead to it once the worker is stopped.
    older = _reference("older-workspaces.md")
    consuming = '"Consuming a report by hand"'
    assert hold.index("mngr stop update-self") < hold.index(consuming)
    _first_index(
        _fenced_commands(_section(older, "## Consuming a report by hand")),
        "reports/consumed/",
    )
    # No gate destroys the worker, deletes its branch, or waits on the user holding the pass.
    every_gate_command = _fenced_commands(gates)
    assert not any(
        "mngr destroy" in command or "git branch" in command
        for command in every_gate_command
    )
    assert not any("run-status hold" in command for command in every_gate_command)
    assert "references/teardown.md" in _skill_section("## 6. Teardown")
    teardown_opening = _section(_reference("teardown.md"), "## Every ending")
    assert '"Every ending"' in hold
    _first_index(_fenced_commands(teardown_opening), "run-status resume-chats")

    relanding = _fenced_commands(_reference("resuming-after-a-decision.md"))
    order = [
        _first_index(relanding, "run-status start"),
        _first_index(relanding, "git merge-base --is-ancestor HEAD mngr/update-self"),
        _first_index(relanding, "worker_agent_id"),
        _first_index(relanding, 'message_chat.py "$WORKER_ID" -m "$MESSAGE"'),
    ]
    assert order == sorted(order)
    # The stopped worker is reached the way 5b's catch-up reaches it: by its id, through a sender
    # that starts it, never by its mngr name. A workspace with no message_chat.py takes the sender
    # in the older-workspaces reference, which every sender reaches through the apply reference.
    applying = _reference("applying-the-update.md")
    assert "applying-the-update.md" in _reference("resuming-after-a-decision.md")
    assert "older-workspaces.md" in _section(applying, "## Messaging the worker")
    without_messenger = _fenced_commands(
        _section(older, "## Sending the worker a message without `message_chat.py`")
    )
    _first_index(
        without_messenger,
        'mngr message "${WORKER_ID:-update-self}" --start -m "$MESSAGE"',
    )
    assert not any(
        "mngr start update-self" in command or "mngr message update-self" in command
        for command in [*relanding, *without_messenger, *_fenced_commands(applying)]
    )


def _list_item(text: str, label: str) -> str:
    """One top-level ``- **<label>**`` item of a markdown list, its nested lines included."""
    start = text.index(f"\n- **{label}**")
    end = text.find("\n- ", start + 1)
    return text[start : None if end == -1 else end]


_CODE_SPAN = re.compile(r"`([^`\n]+)`")


def _code_spans(text: str) -> set[str]:
    return set(_CODE_SPAN.findall(text))


def test_the_apply_takes_the_critical_app_leases_for_any_frontend_it_rebuilds() -> None:
    """One build emits every bundle, the critical apps' included, so a change under any frontend
    or a library they compile in must take the leases."""
    named = _code_spans(
        _section(
            _reference("applying-the-update.md"), "## 4. Take the critical-app leases"
        )
    )
    assert [
        directory
        for directory in _LAYOUT.source_dirs
        if not any(
            f"{directory}/".startswith(path) for path in named if path.endswith("/")
        )
    ] == []


def _passage(text: str, start: str, end: str) -> str:
    """``text`` from ``start`` up to the next ``end`` after it."""
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


@pytest.mark.parametrize(
    ("document", "start", "end"),
    [
        (
            "update-app/SKILL.md",
            "- **A critical app, or a library the critical apps share",
            "\n- ",
        ),
        ("update-app/references/critical-app.md", "## The hard rule", "\n## "),
        (
            "update-app/references/critical-app.md",
            "- **One lease per critical app the pass touches",
            "\n- ",
        ),
        (
            "update-app/references/critical-app.md",
            'git diff --name-only "$BASE" HEAD --',
            "```",
        ),
    ],
    ids=["routing", "hard-rule", "leases", "freshness"],
)
def test_the_critical_app_flow_covers_every_library_the_frontends_compile_in(
    document: str, start: str, end: str
) -> None:
    """A library the careful flow does not name is edited in the served tree, takes no lease, and
    is missed by the go-live freshness check, which then lands a pass built before it changed."""
    passage = _passage(
        (_WORKSPACE_ROOT / ".agents/skills" / document).read_text(encoding="utf-8"),
        start,
        end,
    )
    assert [
        directory
        for directory in _LAYOUT.library_dirs
        if f"{directory}/" not in passage
    ] == []


def _run_prose(repo: Path, script: str) -> str:
    """Run commands lifted from the skill's prose in ``repo``; their stdout."""
    return subprocess.run(
        ["bash", "-c", script], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


_STAMPED_SKILL = (
    "---\nname: mine\nmetadata:\n  exempt-checks: size\n"
    "  exempt-reason: predates-checks\n---\nbody\n"
)


def _workspace_with_a_landed_update(tmp_path: Path) -> tuple[Path, str]:
    """A workspace holding a skill and an app of the user's, with a release merged into it under
    the update's subject. Returns the repo and the merge."""
    repo = tmp_path / "workspace"
    skill_md = repo / ".agents" / "skills" / "mine" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("---\nname: mine\n---\nbody\n")
    (repo / "app.py").write_text("base\n")
    _git_in(tmp_path, "init", "-q", "-b", "main", str(repo))
    _git_in(repo, "config", "user.email", "t@example.com")
    _git_in(repo, "config", "user.name", "t")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "base")
    _git_in(repo, "checkout", "-q", "-b", "release")
    (repo / "release.txt").write_text("release\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "release")
    _git_in(repo, "checkout", "-q", "main")
    _git_in(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "release",
        "-m",
        "update-self: merge upstream template (release)",
    )
    return repo, _git_in(repo, "rev-parse", "HEAD")


def _own_edits(repo: Path, merge: str) -> list[str]:
    """What the suites recipe lists as the worker's own edits: its lookup of the skill-exemption
    commit, and the lines that close the group gathering the paths, run as written."""
    [recipe] = [
        block
        for block in _FENCED_BLOCK.findall(_reference("worker/validation.md"))
        if "validate-paths.txt" in block
    ]
    group = recipe.replace("\\\n", " ").partition("; } |")[0].splitlines()
    last_other_source = next(
        index for index, line in enumerate(group) if "impacted-paths.txt" in line
    )
    lines = [
        f'MERGE="{merge}"',
        *(line for line in group if line.startswith("STAMP=")),
        *group[last_other_source + 1 :],
    ]
    return sorted(set(_run_prose(repo, "\n".join(lines)).split()))


def test_the_skill_exemption_commit_is_not_read_as_an_edit_of_the_workers(
    tmp_path: Path,
) -> None:
    """The stamp writes two frontmatter lines into a user's failing skill, and the worker commits
    them. That commit must not select a suite, and must not end the clean-pull skip, or the first
    update into the release with the checks runs the review gates over every such workspace. The
    prose says so by rule; this runs its own commands to hold it to that, and to hold that
    nothing else rides out under the same exception."""
    guide = _reference("worker.md")
    [stamp_block] = [
        block for block in _FENCED_BLOCK.findall(guide) if "--stamp" in block
    ]
    stamp_lines = stamp_block.splitlines()
    stamp_at = next(i for i, line in enumerate(stamp_lines) if "--stamp" in line)
    # The stamp runs on a clean tree, so its commit holds only what it wrote.
    assert any("git status --porcelain" in line for line in stamp_lines[:stamp_at])
    commit_the_stamp = "\n".join(stamp_lines[stamp_at + 1 :])
    [gate_block] = [
        block
        for block in _FENCED_BLOCK.findall(_reference("worker/review-gates.md"))
        if "M=<merge-sha>" in block
    ]

    repo, merge = _workspace_with_a_landed_update(tmp_path)

    def _gate() -> str:
        return _run_prose(repo, gate_block.replace("<merge-sha>", merge))

    # With no stamp commit both rules read the plain diff, and it is empty.
    assert _own_edits(repo, merge) == []
    assert _gate() == ""

    # What the stamp writes into a user's failing skill, committed by the guide's own lines.
    (repo / ".agents" / "skills" / "mine" / "SKILL.md").write_text(_STAMPED_SKILL)
    _run_prose(repo, commit_the_stamp)
    assert _git_in(repo, "status", "--porcelain") == ""
    assert _git_in(repo, "rev-list", "--count", f"{merge}..HEAD") == "1"

    # It selects nothing, and the gate's test prints the stamped file's name and no diff.
    assert _own_edits(repo, merge) == []
    assert _gate().split() == [".agents/skills/mine/SKILL.md"]

    # A real edit on top is still an edit, for both rules.
    (repo / "app.py").write_text("fixed\n")
    _git_in(repo, "commit", "-q", "-am", "Re-fit the app")
    assert _own_edits(repo, merge) == ["app.py"]
    assert "diff --git a/app.py b/app.py" in _gate()

    # So is a second commit that borrows the stamp's subject: the gate's test reads the newest as
    # the stamp and shows the file it must not touch, with the real edit before it.
    (repo / "app.py").write_text("slipped in\n")
    _git_in(repo, "commit", "-q", "-am", "Record skill-check exemptions")
    names, _, diffs = _gate().partition("diff --git")
    assert names.split() == ["app.py"]
    assert "a/app.py b/app.py" in diffs


def test_a_retry_of_a_rolled_back_release_does_not_read_the_release_as_the_workers_edits(
    tmp_path: Path,
) -> None:
    """A fresh pass that retries a release whose apply rolled back has nothing to merge, so the
    merge the suites recipe finds is the landed attempt's, and the rollback and the worker's revert
    of it both come after it. Each touches every file of the release and together they change
    nothing, so they select nothing: only what the workspace committed in between is listed."""
    repo, merge = _workspace_with_a_landed_update(tmp_path)
    (repo / ".agents" / "skills" / "mine" / "SKILL.md").write_text(_STAMPED_SKILL)
    _git_in(repo, "commit", "-q", "-am", "Record skill-check exemptions")
    # The apply's rollback is a forward commit that puts the tree from before the merge back.
    _git_in(repo, "read-tree", "-u", "--reset", f"{merge}^1")
    _git_in(repo, "commit", "-q", "-m", "Roll back update apply (restore to base)")
    rollback = _git_in(repo, "rev-parse", "HEAD")
    assert not (repo / "release.txt").exists()
    (repo / "notes.py").write_text("the workspace's own work\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "Work done after the rollback")
    _git_in(repo, "revert", "--no-edit", rollback)
    assert (repo / "release.txt").exists()

    assert _own_edits(repo, merge) == ["notes.py"]


# The atomic apply
#
# The orchestration tests inject a recording ``Runner`` (so no real
# ``git``/``npm``/``uv``/``mngr`` runs), a programmable ``HttpClient``, a fake
# ``Spawner``, and a no-op sleeper, and run against a real temporary repo
# directory. The recording runner emulates the build tool's destructive
# behaviour (emptying the bundle directory before writing), so a working
# rollback is distinguishable from one that never deleted anything.

_ROLLBACK = "abc123def456"
_MERGE_REF = "mngr/update-self"
_LIVE_BASE = "http://test-live"
_ASSET_NAME = "index-abc123.js"
_TODAY = "2026-08-19"


def _bundles_the_build_writes(
    repo_root: Path,
) -> tuple[update_frontend_layout.FrontendBundle, ...]:
    """Every bundle the tree's npm workspace builds; the shell's alone in a tree without one."""
    layout = update_frontend_layout.read_frontend_layout(repo_root)
    return layout.bundles if layout.is_npm_workspace else (_SHELL_BUNDLE,)


def _write_bundle(repo_root: Path, stamp: str | None = None) -> None:
    """Write every bundle the tree builds, as one build does."""
    for bundle in _bundles_the_build_writes(repo_root):
        static = repo_root / bundle.static_dir
        (static / "assets").mkdir(parents=True, exist_ok=True)
        (static / "index.html").write_text(
            f'<!doctype html><html><head><script type="module" src="/assets/{_ASSET_NAME}">'
            "</script></head><body></body></html>"
        )
        (static / "assets" / _ASSET_NAME).write_text("console.log('app');")
        if stamp is not None:
            (static / update_layout.BUNDLE_STAMP_FILENAME).write_text(stamp + "\n")


def _bundle_exists(repo_root: Path) -> bool:
    return all(
        (repo_root / bundle.static_dir / "index.html").exists()
        for bundle in update_frontend_layout.read_frontend_layout(repo_root).bundles
    )


def _installed_stamp(repo_root: Path) -> str | None:
    """The served bundle's source stamp: what tells the pre-apply copy (the
    fixture writes none) from a bundle the emulated build produced."""
    return update_apply._read_bundle_stamp(repo_root / _SHELL_BUNDLE.static_dir)


_MNGR_GIT = "https://github.com/imbue-ai/mngr"
_MNGR_REV = "0123456789abcdef0123456789abcdef01234567"


def _mngr_requirement(package: str, subdirectory: str) -> str:
    """The ``--with`` requirement a plugin resolves to at the apply repo's pin."""
    return f"{package} @ git+{_MNGR_GIT}@{_MNGR_REV}#subdirectory={subdirectory}"


_MNGR_BASE = _mngr_requirement("imbue-mngr", "libs/mngr")

# The Python apps a workspace tree carries, as their manifests describe them:
# the shell (critical) and the Screen service (not).
_APP_FIXTURES = (
    ("system_interface", "system-interface", "system-interface", True),
    ("screen", "screen", "screen-service", False),
)


def _write_app(
    repo_root: Path, package: str, project_name: str, executable: str, is_critical: bool
) -> None:
    app_dir = repo_root / update_layout.APPS_DIR / package
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / "pyproject.toml").write_text(
        f'[project]\nname = "{project_name}"\nversion = "0.1.0"\n\n[project.scripts]\n{executable} = "{package}.main:main"\n'
    )
    (app_dir / update_layout.MANIFEST_FILENAME).write_text(
        f'name = "{package}"\ndisplay_name = "{package}"\ninternal = true\ncritical = {str(is_critical).lower()}\n'
    )


def _finish_npm_install(
    node_modules: Path, packages: Mapping[str, object] | None = None
) -> None:
    """Leave ``node_modules`` as a completed npm install of ``packages`` does: holding
    npm's hidden lockfile, which records the tree it installed."""
    node_modules.mkdir(parents=True, exist_ok=True)
    (node_modules / ".package-lock.json").write_text(
        json.dumps({"lockfileVersion": 3, "packages": dict(packages or {})})
    )


_LEFT_PAD = {
    "node_modules/left-pad": {
        "version": "1.3.0",
        "resolved": "https://registry.npmjs.org/left-pad/-/left-pad-1.3.0.tgz",
    }
}

# A dependency a later release's lockfile adds.
_QUERY_CORE = {
    "node_modules/@tanstack/query-core": {
        "version": "5.90.2",
        "resolved": "https://registry.npmjs.org/@tanstack/query-core/-/query-core-5.90.2.tgz",
    }
}


def _write_npm_lockfile(npm_root: Path, packages: Mapping[str, object]) -> None:
    (npm_root / "package-lock.json").write_text(
        json.dumps(
            {"lockfileVersion": 3, "packages": {"": {"name": "system"}, **packages}}
        )
    )


def _npm_ci_installs(
    npm_root: Path, packages: Mapping[str, object]
) -> Callable[[list[str]], None]:
    """An ``on_command`` that makes ``npm ci`` leave a finished install of ``packages``."""

    def install(argv: list[str]) -> None:
        if argv[:2] == ["npm", "ci"]:
            _finish_npm_install(npm_root / "node_modules", packages)

    return install


def _install_from_an_older_lockfile(node_modules: Path) -> None:
    """What an earlier worker-bundle apply left: a finished install of the lockfile its
    merge replaced."""
    _write_npm_lockfile(node_modules.parent, _LEFT_PAD | _QUERY_CORE)
    _finish_npm_install(node_modules, _LEFT_PAD)


def _copy_npm_workspace(repo_root: Path) -> None:
    """The workspace's real npm root manifest under ``repo_root``, and each frontend and library
    directory holding its real package.json."""
    for directory in (update_layout.NPM_ROOT_DIR, *_LAYOUT.source_dirs):
        (repo_root / directory).mkdir(parents=True, exist_ok=True)
        shutil.copy(
            _WORKSPACE_ROOT / directory / "package.json",
            repo_root / directory / "package.json",
        )


def _make_apply_repo(tmp_path: Path) -> Path:
    """A repo root shaped like the live tree: the npm workspace at ``system/`` over every app's frontend."""
    repo_root = tmp_path / "repo"
    _copy_npm_workspace(repo_root)
    # A live workspace has its dependencies installed from its lockfile; a tree without
    # them is the exception, and the tests that want it remove this.
    _write_npm_lockfile(repo_root / update_layout.NPM_ROOT_DIR, {})
    _finish_npm_install(repo_root / update_layout.NPM_ROOT_DIR / "node_modules")
    # The workspace's mngr pin, as build_workspace.sh and the refresh both read it, and
    # its built-in apps named as root members, so any other app here is a user package.
    members = ", ".join(
        f'"{update_layout.APPS_DIR}/{package}"' for package, *_ in _APP_FIXTURES
    )
    (repo_root / update_layout.PYPROJECT_PATH).write_text(
        f"[tool.uv.workspace]\nmembers = [{members}]\n\n"
        "[tool.uv.sources]\n"
        f'imbue-mngr = {{ git = "{_MNGR_GIT}", rev = "{_MNGR_REV}", subdirectory = "libs/mngr" }}\n'
    )
    for package, project_name, executable, is_critical in _APP_FIXTURES:
        _write_app(repo_root, package, project_name, executable, is_critical)
    return repo_root


@pytest.fixture
def apply_repo(tmp_path: Path) -> Path:
    """A repo root that already serves a built bundle, as a live workspace does."""
    repo_root = _make_apply_repo(tmp_path)
    _write_bundle(repo_root)
    return repo_root


@pytest.fixture
def unbuilt_apply_repo(tmp_path: Path) -> Path:
    """A repo root that has never built a bundle, so there is none to snapshot."""
    return _make_apply_repo(tmp_path)


def _unwrap_expendable(argv: list[str]) -> list[str]:
    """Strip the ``sh -c <tag> sh <argv...>`` wrapper the hungry steps carry."""
    if argv[:2] == ["sh", "-c"] and argv[3:4] == ["sh"]:
        return argv[4:]
    return argv


def _tagging_expend(argv: Sequence[str]) -> list[str]:
    """A recognizable stand-in for ``as_expendable`` (the real one is inert when
    the tree carries no oom_priority package, as these temp repos do not)."""
    return ["sh", "-c", "expendable-tag", "sh", *argv]


class _Result(subprocess.CompletedProcess[str]):
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        super().__init__(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


@dataclass
class _RecordingRunner(update_runtime.Runner):
    """Records every ``run`` call; returns canned results keyed by argv prefix.

    A response may be a single ``_Result`` or a list consumed in order (the
    last entry repeats). When ``repo_root`` is set, ``npm run build`` also
    *behaves* like the real build tool: it empties the bundle directory first
    and only writes a new bundle if the canned result is a success.
    ``on_command`` (when set) observes every unwrapped argv as it runs -- used
    to capture mid-flight state like the marker's existence at merge time.
    """

    calls: list[list[str]] = field(default_factory=list)
    raw_calls: list[list[str]] = field(default_factory=list)
    cwds: list[str | None] = field(default_factory=list)
    envs: list[dict | None] = field(default_factory=list)
    timeouts: list[float | None] = field(default_factory=list)
    executables: dict[str, str] = field(default_factory=dict)
    repo_root: Path | None = None
    is_build_output_written: bool = True
    # Apps whose bundle the emulated build leaves unwritten (a build that died after
    # emitting the first bundle), by ``FrontendBundle.app``.
    unwritten_bundle_apps: frozenset[str] = frozenset()
    # What the emulated build's postbuild step stamps the bundle with (None =
    # a build with no git repo, which writes no stamp).
    build_stamp: str | None = None
    on_command: Callable[[list[str]], None] | None = None
    _responses: dict[tuple[str, ...], object] = field(default_factory=dict)

    def respond(self, prefix: tuple[str, ...], result: object) -> None:
        self._responses[prefix] = result

    def which(self, executable: str) -> str | None:
        return self.executables.get(executable)

    def run_process_group(self, argv: Sequence[str], **kwargs) -> _Result:
        return self.run(argv, **kwargs)

    def run(self, argv: Sequence[str], **kwargs) -> _Result:
        self.raw_calls.append(list(argv))
        argv_list = _unwrap_expendable(list(argv))
        self.calls.append(argv_list)
        cwd = kwargs.get("cwd")
        self.cwds.append(None if cwd is None else str(cwd))
        self.envs.append(kwargs.get("env"))
        self.timeouts.append(kwargs.get("timeout"))
        if self.on_command is not None:
            self.on_command(argv_list)
        result = self._canned_result(argv_list)
        if argv_list[:3] == ["npm", "run", "build"] and self.repo_root is not None:
            self._emulate_build(result.returncode == 0)
        return result

    def _canned_result(self, argv_list: list[str]) -> _Result:
        # Longest prefix wins, so a test can narrow one of the broad defaults
        # `_apply_runner` registers (e.g. ("git", "log")) for a single command.
        by_specificity = sorted(
            self._responses.items(), key=lambda item: len(item[0]), reverse=True
        )
        for prefix, result in by_specificity:
            if tuple(argv_list[: len(prefix)]) == prefix:
                if isinstance(result, list):
                    result = result.pop(0) if len(result) > 1 else result[0]
                if isinstance(result, BaseException):
                    raise result
                assert isinstance(result, _Result)
                return result
        return _Result()

    def _emulate_build(self, is_successful: bool) -> None:
        assert self.repo_root is not None
        # vite's `emptyOutDir: true` -- each bundle's output is destroyed before any
        # new output is written, so a failure part-way through leaves nothing.
        bundles = _bundles_the_build_writes(self.repo_root)
        for bundle in bundles:
            shutil.rmtree(self.repo_root / bundle.static_dir, ignore_errors=True)
        if is_successful and self.is_build_output_written:
            _write_bundle(self.repo_root, self.build_stamp)
            for bundle in bundles:
                if bundle.app in self.unwritten_bundle_apps:
                    shutil.rmtree(self.repo_root / bundle.static_dir)

    def argvs_starting(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls if tuple(c[: len(prefix)]) == prefix]

    def cwds_of(self, *prefix: str) -> list[str | None]:
        """Where each command starting with ``prefix`` ran, in order."""
        return [
            cwd
            for call, cwd in zip(self.calls, self.cwds)
            if tuple(call[: len(prefix)]) == prefix
        ]

    def ran(self, *prefix: str) -> bool:
        return bool(self.argvs_starting(*prefix))


class _FakeHttp(update_runtime.HttpClient):
    """Returns whatever ``responder(url)`` yields for the health-probe GETs;
    ``page_responder`` drives the frontend probe and defaults to a healthy
    built app shell."""

    def __init__(
        self,
        responder: Callable[[str], int | None],
        page_responder: Callable[[str], update_runtime.FetchedPage | None]
        | None = None,
    ) -> None:
        self._responder = responder
        self._page_responder = page_responder or _built_app_page
        self.get_urls: list[str] = []
        self.page_urls: list[str] = []

    def get_status(self, url: str, timeout: float) -> int | None:
        self.get_urls.append(url)
        return self._responder(url)

    def get_page(self, url: str, timeout: float) -> update_runtime.FetchedPage | None:
        self.page_urls.append(url)
        return self._page_responder(url)


def _health_page(url: str) -> update_runtime.FetchedPage:
    """A health route answering as one does: 200 with a JSON body."""
    return update_runtime.FetchedPage(
        status=200,
        body='{"status": "ok"}',
        headers={"content-type": "application/json"},
    )


def _built_app_page(url: str) -> update_runtime.FetchedPage:
    if url.endswith(update_probes.HEALTH_PATH):
        return _health_page(url)
    if url.endswith(".js"):
        return update_runtime.FetchedPage(
            status=200,
            body="console.log('app');",
            headers={"content-type": "text/javascript"},
        )
    return update_runtime.FetchedPage(
        status=200,
        body=f'<!doctype html><script type="module" src="/assets/{_ASSET_NAME}"></script>',
        headers={
            "content-type": "text/html",
            update_probes.FRONTEND_BUILT_HEADER: "true",
        },
    )


def _placeholder_page(url: str) -> update_runtime.FetchedPage:
    return update_runtime.FetchedPage(
        status=200,
        body="<!doctype html><p>Frontend not built</p>",
        headers={
            "content-type": "text/html",
            update_probes.FRONTEND_BUILT_HEADER: "false",
        },
    )


@dataclass
class _FakeSpawned:
    output: str = ""
    exited: bool = False
    terminated: bool = False
    pid: int = 0

    def terminate(self) -> None:
        self.terminated = True

    def has_exited(self) -> bool:
        return self.exited

    def read_output(self) -> str:
        return self.output


@dataclass
class _FakeSpawner(update_runtime.Spawner):
    output: str = ""
    exited: bool = False
    spawns: list[list[str]] = field(default_factory=list)
    raw_spawns: list[list[str]] = field(default_factory=list)
    envs: list[dict] = field(default_factory=list)
    last: _FakeSpawned | None = None
    # A boot that never starts, as subprocess reports one: not an exit code.
    spawn_error: OSError | None = None
    # When set, only the boot whose argv starts with this executable has exited
    # (with ``output``); every other boot stays up, as the shell's does while the
    # chat's fails.
    exited_argv0: str | None = None

    def spawn(
        self, argv: Sequence[str], cwd: str, env: dict, output_path: Path
    ) -> _FakeSpawned:
        if self.spawn_error is not None:
            raise self.spawn_error
        self.raw_spawns.append(list(argv))
        unwrapped = _unwrap_expendable(list(argv))
        self.spawns.append(unwrapped)
        self.envs.append(dict(env))
        is_exited = self.exited
        if self.exited_argv0 is not None:
            is_exited = unwrapped[0] == self.exited_argv0
        self.last = _FakeSpawned(
            output=self.output, exited=is_exited, pid=40000 + len(self.spawns)
        )
        return self.last


class _Clock:
    """A deterministic stand-in for ``time.time`` the tests can advance."""

    def __init__(self, start: float = 1000.0) -> None:
        self.value = start

    def __call__(self) -> float:
        self.value += 1.0
        return self.value


# Every supervised program a fixture tree can run, so the canned status answers
# whatever set the verdict asks about.
_FIXTURE_PROGRAMS = (
    "system_interface",
    "chat",
    "terminal",
    "terminal-pty",
    "files",
    "screen",
)


def _supervisor_status(
    pid: int, programs: Sequence[str] = _FIXTURE_PROGRAMS
) -> _Result:
    """A ``supervisorctl status`` answer: every program settled on ``pid``."""
    return _Result(
        stdout="".join(
            f"{program}   RUNNING   pid {pid}, uptime 0:00:05\n" for program in programs
        )
    )


def _apply_runner(name_status: str, repo_root: Path) -> _RecordingRunner:
    runner = _RecordingRunner(repo_root=repo_root)
    # A live stack that has settled: the same pid on every status call.
    runner.respond(("supervisorctl", "status"), _supervisor_status(4242))
    # The one-shot boot converge has already finished, so the post-success
    # apt-upgrade wait falls straight through.
    runner.respond(
        ("supervisorctl", "status", "env-converge"),
        _Result(stdout="env-converge   EXITED   Oct 28 11:00 PM"),
    )
    # Clean for the precondition check. The rollback's own "is anything staged
    # to commit" question is the index diff, and by then the restore has
    # staged the reverted paths.
    runner.respond(("git", "status", "--porcelain"), _Result(stdout=""))
    runner.respond(("git", "diff", "--cached", "--quiet"), _Result(returncode=1))
    # Not yet merged: the merge-base ancestor check answers "no".
    runner.respond(("git", "merge-base", "--is-ancestor"), _Result(returncode=1))
    # No merge left staged by a killed apply (the MERGE_HEAD lookup).
    runner.respond(("git", "rev-parse", "--verify"), _Result(returncode=1))
    runner.respond(("git", "rev-parse", "--short=7"), _Result(stdout="abc1234"))
    runner.respond(("git", "rev-parse", "HEAD"), _Result(stdout=_ROLLBACK))
    runner.respond(("git", "rev-parse", _MERGE_REF), _Result(stdout="fedcba9876543"))
    runner.respond(("git", "diff"), _Result(stdout=name_status))
    runner.respond(
        ("git", "log"), _Result(stdout=f"{_ROLLBACK} Initial workspace commit")
    )
    # Nothing committed locally past the target, so no rollback to revert.
    runner.respond(("git", "log", "--topo-order"), _Result(stdout=""))
    runner.respond(("git", "rev-list"), _Result(stdout=_ROLLBACK))
    runner.respond(("git", "describe"), _Result(returncode=128))
    # The uv cache beside the repo, so the venv targets land under the test's own dir.
    runner.respond(
        ("uv", "cache", "dir"), _Result(stdout=f"{_uv_cache_dir(repo_root)}\n")
    )
    return runner


def _uv_cache_dir(repo_root: Path) -> Path:
    return repo_root.parent / "cache" / "uv"


def _apply(
    runner: _RecordingRunner,
    http: _FakeHttp,
    spawner: _FakeSpawner,
    repo_root: Path,
    *,
    merge_ref: str = _MERGE_REF,
    ff_only: bool = True,
    worker_tree: Path | None = None,
    target_ref: str | None = None,
    is_pid_live: Callable[[int], bool] = lambda pid: False,
    expend: Callable[[Sequence[str]], list[str]] = _tagging_expend,
    sweep_homes: Sequence[Path] = (),
    clock: _Clock | None = None,
    require_machine: Callable[[str], None] | None = None,
) -> int:
    return update_apply.apply_update(
        merge_ref,
        repo_root,
        ff_only=ff_only,
        worker_tree=worker_tree,
        target_ref=target_ref,
        runner=runner,
        http=http,
        spawner=spawner,
        sleeper=lambda _seconds: None,
        base_url=_LIVE_BASE,
        now=clock if clock is not None else _Clock(),
        today=_TODAY,
        is_pid_live=is_pid_live,
        expend=expend,
        sweep_homes=sweep_homes,
        require_machine=require_machine,
    )


def _all_healthy(_url: str) -> int:
    return 200


def _no_sleep(_seconds: float) -> None:
    return None


def _is_live(url: str) -> bool:
    return url.startswith(_LIVE_BASE)


def _snapshot_copy(repo_root: Path, name: str) -> Path:
    return (
        repo_root
        / update_apply_contract.STATE_DIR_REL
        / update_apply_contract.SNAPSHOTS_DIRNAME
        / name
    )


def _placeholder_after(runner: _RecordingRunner, *prefix: str):
    """A page responder that serves the placeholder once ``prefix`` has run.

    The shape every regression test needs: a healthy app shell for the
    baseline probe, and a broken one from the step under test onwards.
    """

    def page_responder(url: str) -> update_runtime.FetchedPage:
        return _placeholder_page(url) if runner.ran(*prefix) else _built_app_page(url)

    return page_responder


def _refreshed_the_view(runner: _RecordingRunner, repo_root: Path) -> bool:
    return runner.ran(
        "uv",
        "run",
        "--no-sync",
        str(repo_root / "system/scripts/refresh_workspace_view.py"),
    )


def _marker_exists(repo_root: Path) -> bool:
    return update_apply_contract.marker_path(repo_root).exists()


def _plant_marker(
    repo_root: Path,
    *,
    dri_agent: str = "the-lead",
    merge_ref: str = _MERGE_REF,
    phase: str = update_apply_contract.PHASE_BUILT,
    pid: int = 12345,
    updated_at: float = 1000.0,
    live_service_restarted: bool = False,
    provisioner_ran: bool = False,
    snapshots: list | None = None,
    frontend_expected: bool | None = True,
) -> "update_apply_contract.ApplyMarker":
    """Write the marker an interrupted apply would have left behind."""
    marker = update_apply_contract.ApplyMarker(
        dri_agent=dri_agent,
        rollback_to=_ROLLBACK,
        merge_ref=merge_ref,
        target_ref=None,
        ff_only=True,
        worker_tree=None,
        phase=phase,
        pid=pid,
        started_at=updated_at - 10,
        updated_at=updated_at,
        provisioner_ran=provisioner_ran,
        live_service_restarted=live_service_restarted,
        frontend_expected=frontend_expected,
        snapshots=snapshots or [],
    )
    update_apply_contract.write_marker(marker, repo_root, now=lambda: updated_at)
    return marker


def _plant_snapshotted_marker(repo_root: Path, **kwargs) -> list:
    """Take a real pre-apply copy of the bundle, then plant a marker naming it.

    The state a frontend apply killed after its snapshot step leaves behind,
    and the starting point of every recover test that has something to restore.
    """
    plan = _plan(["system/apps/system_interface/frontend/src/App.ts"])
    snapshots = update_environment.take_snapshots(
        plan,
        repo_root,
        update_environment.resolve_tool_destinations(plan, _RecordingRunner()),
        [],
    )
    _plant_marker(repo_root, snapshots=snapshots, **kwargs)
    return snapshots


def _named_as_an_older_apply(
    snapshots: Sequence[update_apply_contract.SnapshotRecord],
) -> list[update_apply_contract.SnapshotRecord]:
    """``snapshots`` with the shell's copy renamed ``bundle``, as an older apply named it."""
    renamed = []
    for record in snapshots:
        if record.name == _SHELL_BUNDLE.snapshot_name:
            older_copy = Path(record.copy).with_name("bundle")
            Path(record.copy).rename(older_copy)
            record = update_apply_contract.SnapshotRecord(
                name="bundle", source=record.source, copy=str(older_copy)
            )
        renamed.append(record)
    return renamed


def _read_emergency(repo_root: Path) -> dict:
    return json.loads(update_apply_contract.emergency_path(repo_root).read_text())


_RESTART = ("mngr", "start", "--restart", "system-services")
_PROVISION = ("bash", update_layout.PROVISIONER_SCRIPT)

_FRONTEND_DIFF = "M\tsystem/apps/system_interface/frontend/src/views/Chat.ts\n"
_BACKEND_DIFF = "M\tsystem/apps/system_interface/imbue/system_interface/server.py\n"
_CHAT_FRONTEND_DIFF = "M\tsystem/apps/chat/frontend/src/views/Thread.ts\n"
_SETTINGS_DIFF = "M\t.mngr/settings.toml\n"
_APT_SNAPSHOT_DIFF = "M\t.mngr/apt-snapshot-timestamp\n"
_BACKEND_MANIFEST_DIFF = "M\tuv.lock\n"
_APP_PYPROJECT_DIFF = "M\tsystem/apps/browser/pyproject.toml\n"
_FRONTEND_MANIFEST_DIFF = "M\tsystem/apps/system_interface/frontend/package.json\n"
_DOCS_DIFF = "M\tREADME.md\nM\t.agents/changelog/some-entry.md\n"


# plan_apply

# The real tree's provisioner inputs: the entry point, the apt snapshot
# timestamp, and whatever setup_system.sh chains today.
_PROVISIONER_INPUTS = update_classification.read_provisioner_inputs(_WORKSPACE_ROOT)


# A user app: a standalone project the root members do not name, with a venv of its own.
_USER_APP = "system/apps/weather_dashboard"


def _plan(paths: list[str]) -> update_classification.ApplyPlan:
    return update_classification.plan_apply(
        paths, _PROVISIONER_INPUTS, [_USER_APP], _LAYOUT
    )


@pytest.mark.parametrize(
    ("path", "is_backend_manifest", "is_app_pyproject"),
    [
        ("system/apps/system_interface/pyproject.toml", False, True),
        ("system/apps/browser/pyproject.toml", False, True),
        # A built-in app the release adds installs into the venv like the others.
        ("system/apps/notebook/pyproject.toml", False, True),
        # A user app's own sync installs it; the workspace venv never holds it.
        (f"{_USER_APP}/pyproject.toml", False, False),
        ("uv.lock", True, False),
        ("pyproject.toml", True, False),
        # Not a Python manifest, but it decides which plugins the mngr tool's
        # reinstall carries: a release that only assigns an existing plugin to the
        # tool changes nothing else, and without this would never register it.
        (update_layout.PLUGIN_MANIFEST_PATH, True, False),
        # Source an editable install already serves, and files no install reads.
        ("system/apps/browser/src/browser/runner.py", False, False),
        ("system/apps/system_interface/imbue/system_interface/server.py", False, False),
        ("system/apps/chat/app.toml", False, False),
        # Pyprojects nested where an app's would be, but deeper.
        ("system/apps/browser/src/browser/pyproject.toml", False, False),
        ("system/apps/system_interface/imbue/pyproject.toml", False, False),
    ],
)
def test_plan_apply_classifies_each_environment_manifest(
    path: str, is_backend_manifest: bool, is_app_pyproject: bool
) -> None:
    # The workspace venv is every app's only install, and an app's console scripts
    # reach it only through a sync: a pyproject edit that leaves uv.lock alone (a new
    # entry point) must still trigger one, or the restart execs a script that is not there.
    # Only the root manifests and the plugin manifest feed the mngr tool as well.
    plan = _plan([path])

    assert plan.backend_manifest is is_backend_manifest
    assert plan.app_pyproject is is_app_pyproject
    assert plan.resyncs_venv is (is_backend_manifest or is_app_pyproject)


def test_plan_apply_maps_each_change_class() -> None:
    plan = _plan(
        [
            "system/apps/system_interface/frontend/src/views/Chat.ts",
            "system/apps/system_interface/imbue/system_interface/server.py",
            "system/apps/system_interface/frontend/package.json",
            "system/apps/system_interface/pyproject.toml",
            "system/scripts/setup_system.sh",
        ]
    )
    assert plan.frontend_src and plan.frontend_manifest
    assert plan.backend_src and plan.app_pyproject
    assert plan.provisioner


def test_plan_apply_keys_the_provisioner_run_on_what_it_reads() -> None:
    # The provisioner never reads the create config, so no re-run for it; the
    # apt snapshot timestamp is the one .mngr/ file it does read.
    assert not _plan([".mngr/settings.toml"]).provisioner
    assert _plan([".mngr/apt-snapshot-timestamp"]).provisioner
    # An installer the entry point chains counts even though the entry point
    # itself did not change: a pin bump in it alone must reinstall the binary.
    assert _plan(["system/scripts/install_secret_scanners.sh"]).provisioner
    # A sibling script the provisioner never runs does not.
    assert not _plan(["system/scripts/seed_home_skeleton.sh"]).provisioner


def test_plan_apply_rebuilds_the_frontends_when_the_mngr_pin_moves() -> None:
    # The bundles compile in the embed contract and the service icons fetched from the
    # pinned commit, so a release whose only change is the pin still re-emits them.
    plan = _plan([update_layout.PYPROJECT_PATH, "uv.lock"])

    assert plan.frontend_src and plan.backend_manifest


@pytest.mark.parametrize(
    "path",
    [
        "system/apps/system_interface/frontend/src/views/Chat.ts",
        # Everything under frontend/ counts, not just src/: the entry
        # document, the build configs and the public assets all change the
        # emitted bundle.
        "system/apps/system_interface/frontend/index.html",
        "system/apps/system_interface/frontend/vite.config.ts",
        "system/apps/system_interface/frontend/tsconfig.json",
        "system/apps/system_interface/frontend/public/logo.svg",
        # Every other frontend and the library compile into a bundle too; so does the tooling every
        # build reads.
        "system/apps/chat/frontend/src/index.ts",
        "system/apps/chat/frontend/chat.html",
        "system/apps/getting_started/frontend/src/index.ts",
        "system/apps/getting_started/frontend/index.html",
        "system/apps/files/frontend/src/index.ts",
        "system/apps/files/frontend/vite.config.ts",
        "system/apps/routines/frontend/src/views/App.ts",
        "system/apps/routines/frontend/index.html",
        "system/apps/style_guide/frontend/src/views/StyleGuidePage.ts",
        "system/apps/onboarding_checklist/frontend/src/views/ChecklistPage.ts",
        "system/apps/system_monitor/frontend/src/views/App.ts",
        "system/libs/workspace_ui/src/base.css",
        "system/tsconfig.base.json",
    ],
)
def test_plan_apply_counts_every_frontend_file_not_just_src(path: str) -> None:
    plan = _plan([path])
    assert plan.frontend_src and not plan.frontend_manifest


@pytest.mark.parametrize(
    "path",
    [
        "system/package.json",
        "system/package-lock.json",
    ],
)
def test_plan_apply_reads_the_npm_root_manifest_and_lockfile(path: str) -> None:
    plan = _plan([path])
    assert plan.frontend_manifest and not plan.frontend_src


def _npm_workspace_packages() -> list[str]:
    """Every package of the frontends' npm workspace, as ``system/package.json`` declares it."""
    manifest = json.loads(
        (_WORKSPACE_ROOT / update_layout.NPM_ROOT_DIR / "package.json").read_text()
    )
    return [
        f"{update_layout.NPM_ROOT_DIR}/{package}" for package in manifest["workspaces"]
    ]


@pytest.mark.parametrize("package", _npm_workspace_packages())
def test_plan_apply_rebuilds_on_a_change_to_any_package_the_build_compiles(
    package: str,
) -> None:
    """A package of the npm workspace the plan does not know is one whose change lands without a
    rebuild, leaving every page on the bundle built before it."""
    assert _plan([f"{package}/src/index.ts"]).frontend_src
    manifest_plan = _plan([f"{package}/package.json"])
    assert manifest_plan.frontend_manifest and not manifest_plan.frontend_src


def test_every_app_the_npm_build_emits_has_a_bundle_the_apply_can_find() -> None:
    """An app whose ``postbuild`` writes no stamp the apply can read has a bundle the apply cannot
    locate, so every frontend apply builds live and none installs the worker's tested bundles."""
    apps = {
        package
        for package in _npm_workspace_packages()
        if package.startswith(f"{update_layout.APPS_DIR}/")
    }
    assert _LAYOUT.unlocated == ()
    assert apps == {bundle.frontend_dir for bundle in _LAYOUT.bundles}


@pytest.mark.parametrize(
    "path",
    [
        "system/apps/system_interface/imbue/system_interface/server_test.py",
        "system/apps/system_interface/imbue/system_interface/test_layout_pipeline.py",
    ],
)
def test_plan_apply_ignores_backend_test_files(path: str) -> None:
    # No running process imports these, so they cannot leave the live backend
    # stale -- and bouncing the services agent for one blips the user's UI.
    assert not _plan([path]).backend_src


# apply: happy paths per change class


def test_apply_frontend_only_builds_refreshes_and_restarts(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy)

    code = _apply(runner, http, _FakeSpawner(), apply_repo)

    assert code == 0
    assert runner.ran("npm", "run", "build")
    # Every apply restarts the services agent, a frontend-only one included.
    assert runner.ran(*_RESTART)
    assert not runner.ran(*_PROVISION)
    assert _refreshed_the_view(runner, apply_repo)
    assert runner.ran("git", "merge", "--ff-only", _MERGE_REF)
    assert _bundle_exists(apply_repo)
    # Every exit path clears the marker; success also discards the snapshots.
    assert not _marker_exists(apply_repo)
    assert not _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).parent.exists()


def test_apply_backend_change_preflights_restarts_and_probes(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy)
    spawner = _FakeSpawner()

    code = _apply(runner, http, spawner, apply_repo)

    assert code == 0
    # Pre-flight boots the venv's entry point on a throwaway port before the restart.
    assert spawner.spawns == [_shell_preflight_argv(apply_repo)]
    assert runner.ran(*_RESTART)
    assert any(
        _is_live(url) and update_probes.HEALTH_PATH in url for url in http.get_urls
    )
    assert not runner.ran("npm", "run", "build")


def _venv_entry_point(repo_root: Path, script: str) -> str:
    """Where a pre-flight finds an app's console script: the workspace venv's bin directory."""
    return str(repo_root / ".venv" / "bin" / script)


class _AbsoluteFolder:
    """Equal to any absolute path: the scratch folder a pre-flight boot picks for itself."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, str) and Path(other).is_absolute()


_SCRATCH_FOLDER = _AbsoluteFolder()


def _shell_preflight_argv(repo_root: Path) -> list[object]:
    """The shell's pre-flight boot: its console script as a preview, with its state and presence in a scratch folder."""
    return [
        _venv_entry_point(repo_root, "system-interface"),
        "--state-dir",
        _SCRATCH_FOLDER,
        "--presence-dir",
        _SCRATCH_FOLDER,
        "--preview",
    ]


_OOM_TAGGER = "system/services/oom_priority/bin/oom_tag_service.py"


def _supervisord_exec_target(program_conf: Path) -> list[str]:
    """The argv a supervisord program finally execs: what follows the memory tagger's band
    key, or, when that is a ``bash -c`` script, what follows the script's last ``exec``."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(program_conf)
    (section,) = [name for name in parser.sections() if name.startswith("program:")]
    words = shlex.split(parser[section]["command"])
    tagged = words[words.index(_OOM_TAGGER) + 2 :]
    if tagged[:2] != ["bash", "-c"]:
        return tagged
    script = shlex.split(tagged[2])
    last_exec = len(script) - 1 - script[::-1].index("exec")
    return script[last_exec + 1 :]


@pytest.mark.parametrize(
    ("program_conf", "preflight", "extra_args"),
    [
        (
            "system_interface.conf",
            update_probes.preflight,
            [
                "--state-dir",
                _SCRATCH_FOLDER,
                "--presence-dir",
                _SCRATCH_FOLDER,
                "--preview",
            ],
        ),
        ("chat.conf", update_probes.preflight_chat, ["--preflight"]),
    ],
)
def test_the_preflight_boots_the_install_supervisord_runs(
    program_conf: str, preflight, extra_args: list[object]
) -> None:
    # The pre-flight exists to boot what the restart will boot. Read off the real tree's
    # program lines, so a program that moves to another install moves the pre-flight too.
    spawner = _FakeSpawner()

    verdict = preflight(
        _WORKSPACE_ROOT,
        _FakeHttp(_all_healthy),
        spawner,
        _no_sleep,
        expend=list,
    )

    assert verdict is None
    executable, *program_args = _supervisord_exec_target(
        _WORKSPACE_ROOT / "system" / "supervisord.conf.d" / program_conf
    )
    assert spawner.spawns == [
        [str(_WORKSPACE_ROOT / executable), *program_args, *extra_args]
    ]


def test_the_shell_preflight_keeps_its_state_out_of_the_tree() -> None:
    # The shell resolves its default state and presence folders against its working
    # directory, the app's folder in a pre-flight, and writes into them as it starts; a
    # boot left to its defaults leaves files in the tree that the next apply refuses as
    # uncommitted changes.
    spawner = _FakeSpawner()

    update_probes.preflight(
        _WORKSPACE_ROOT, _FakeHttp(_all_healthy), spawner, _no_sleep, expend=list
    )

    (argv,) = spawner.spawns
    for flag in ("--state-dir", "--presence-dir"):
        assert flag in argv, f"the pre-flight boot leaves {flag} to its in-tree default"
        folder = Path(argv[argv.index(flag) + 1])
        assert folder.is_absolute()
        assert not folder.is_relative_to(_WORKSPACE_ROOT)
        assert not folder.parent.exists(), "the boot's scratch folder outlived it"


def _write_chat_program(repo_root: Path) -> None:
    """Give the tree a chat program of its own."""
    entry = repo_root / update_probes.CHAT_PROGRAM_ENTRY
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("")


def test_apply_preflights_the_chat_app_beside_the_shell_when_the_tree_runs_one(
    apply_repo: Path, monkeypatch
) -> None:
    # The chat is the process that imports mngr and the harness plugins, so a
    # merged tree whose chat cannot boot must be rejected before the restart,
    # not rolled back after it.
    monkeypatch.setenv("MNGR_AGENT_ID", "the-lead-agent-id")
    _write_chat_program(apply_repo)
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner()

    code = _apply(runner, _FakeHttp(_all_healthy), spawner, apply_repo)

    assert code == 0
    assert spawner.spawns == [
        _shell_preflight_argv(apply_repo),
        [_venv_entry_point(apply_repo, "chat-app"), "--preflight"],
    ]
    chat_env = spawner.envs[1]
    assert chat_env["CHAT_HOST"] == "127.0.0.1"
    assert chat_env["CHAT_PORT"].isdigit()
    assert "MNGR_AGENT_ID" not in chat_env
    assert runner.ran(*_RESTART)


def test_a_failed_chat_preflight_never_restarts_the_live_service(
    apply_repo: Path,
) -> None:
    _write_chat_program(apply_repo)
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(
        output="ModuleNotFoundError: No module named 'imbue.mngr_claude'",
        exited_argv0=_venv_entry_point(apply_repo, "chat-app"),
    )

    def shell_boots_and_the_chat_does_not(url: str) -> int | None:
        if _is_live(url):
            return 200
        chat_port = spawner.envs[-1].get("CHAT_PORT") if spawner.envs else None
        return None if chat_port is not None and f":{chat_port}/" in url else 200

    code = _apply(
        runner, _FakeHttp(shell_boots_and_the_chat_does_not), spawner, apply_repo
    )

    assert code == 2
    assert not runner.ran(*_RESTART)
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert spawner.last is not None and spawner.last.terminated


def test_apply_skips_the_chat_preflight_for_a_tree_without_a_chat_program(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner()

    code = _apply(runner, _FakeHttp(_all_healthy), spawner, apply_repo)

    assert code == 0
    assert spawner.spawns == [_shell_preflight_argv(apply_repo)]


def test_apply_apt_snapshot_change_provisions_before_any_restart(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_APT_SNAPSHOT_DIFF + _BACKEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    provision_index = runner.calls.index(list(_PROVISION))
    restart_index = runner.calls.index(list(_RESTART))
    assert provision_index < restart_index


def test_apply_settings_change_restarts_without_a_provisioner_run(
    apply_repo: Path,
) -> None:
    # setup_system.sh never reads .mngr/settings.toml, so a settings-only
    # release must not pay its 1800s-budget run (and risk a spurious
    # provision-incomplete record); the live reader is bounced instead.
    runner = _apply_runner(_SETTINGS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not runner.ran(*_PROVISION)
    assert runner.ran(*_RESTART)


def test_apply_backend_manifest_refreshes_every_environment(apply_repo: Path) -> None:
    # A backend manifest moves both environments' closures: the mngr tool and the
    # root venv every app runs from. No app has a tool of its own to reinstall.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    installs = runner.argvs_starting("uv", "tool", "install")
    assert [argv[3] for argv in installs] == [_MNGR_BASE]
    assert runner.ran("uv", "sync", "--all-packages", "--frozen")
    assert runner.ran(*_RESTART)


def test_apply_fetches_the_mngr_assets_the_pin_carries(apply_repo: Path) -> None:
    # A worker's bundle means no frontend build runs, and the prebuild hook is the only
    # other caller: without this the fetched tree (and the style-guide symlink into it)
    # is whatever the last build left.
    script = apply_repo / update_layout.MNGR_ASSETS_SCRIPT
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/usr/bin/env bash\n")
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert runner.ran("bash", str(script))


def test_apply_skips_the_asset_fetch_in_a_tree_that_has_no_such_script(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert not runner.argvs_starting("bash")


def test_apply_backend_source_change_rebuilds_no_environment(
    apply_repo: Path,
) -> None:
    # The venv's editable install serves an app's source as it lands, so a source
    # change needs only the restart: no tool install and no sync.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not runner.ran("uv", "tool", "install")
    assert not runner.ran("uv", "sync")
    assert runner.ran(*_RESTART)


@dataclass
class _SyncObservingSpawner(_FakeSpawner):
    """Records, at each boot, whether ``runner`` had synced the workspace venv yet."""

    runner: _RecordingRunner | None = None
    synced_at_boot: list[bool] = field(default_factory=list)

    def spawn(
        self, argv: Sequence[str], cwd: str, env: dict, output_path: Path
    ) -> _FakeSpawned:
        assert self.runner is not None
        self.synced_at_boot.append(
            self.runner.ran("uv", "sync", "--all-packages", "--frozen")
        )
        return super().spawn(argv, cwd, env, output_path)


def test_apply_an_apps_pyproject_change_resyncs_the_venv_before_the_preflight(
    apply_repo: Path,
) -> None:
    # An app's pyproject can add a console script without moving uv.lock, and the
    # pre-flight and the restart both exec it from the venv, so the sync comes first.
    runner = _apply_runner(_APP_PYPROJECT_DIFF, apply_repo)
    spawner = _SyncObservingSpawner(runner=runner)

    code = _apply(runner, _FakeHttp(_all_healthy), spawner, apply_repo)

    assert code == 0
    assert spawner.synced_at_boot == [True]


def test_apply_an_apps_pyproject_change_leaves_the_mngr_tool_alone(
    apply_repo: Path, capsys
) -> None:
    # Nothing an app declares reaches the mngr tool, so an app-only release syncs a fresh
    # venv and swaps it in, and neither copies nor reinstalls the tool.
    runner = _apply_runner(_APP_PYPROJECT_DIFF, apply_repo)  # no tools on PATH

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    _, env = _fresh_venv_sync(runner)
    assert _venv_target(apply_repo) == Path(
        os.path.realpath(env["UV_PROJECT_ENVIRONMENT"])
    )
    assert not runner.ran("uv", "tool", "install")
    assert "nothing to copy aside for 'tool-imbue-mngr'" not in capsys.readouterr().err


def test_apply_frontend_only_change_reinstalls_no_tool(apply_repo: Path) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not runner.ran("uv", "tool", "install")


def test_apply_docs_only_still_preflights_restarts_and_probes(apply_repo: Path) -> None:
    # Nothing to build, refresh or provision -- but the restart is not keyed
    # on the diff (no per-path rule stays complete), so it happens anyway, with
    # the pre-flight and the probes around it.
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy)
    spawner = _FakeSpawner()

    code = _apply(runner, http, spawner, apply_repo)

    assert code == 0
    assert runner.ran("git", "merge", "--ff-only", _MERGE_REF)
    assert not runner.ran("npm")
    assert not runner.ran(*_PROVISION)
    assert spawner.spawns == [_shell_preflight_argv(apply_repo)]
    assert runner.ran(*_RESTART)
    assert any(
        _is_live(url) and update_probes.HEALTH_PATH in url for url in http.get_urls
    )
    assert not _marker_exists(apply_repo)


def test_apply_ordinary_merge_mode_uses_no_ff(apply_repo: Path) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo, ff_only=False
    )

    assert code == 0
    assert runner.ran("git", "merge", "--no-ff", "--no-edit", _MERGE_REF)
    assert not runner.ran("git", "merge", "--ff-only")


def test_apply_refused_merge_changes_nothing_and_exits_1(apply_repo: Path) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(
        ("git", "merge", "--ff-only"), _Result(returncode=128, stderr="not possible")
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 1
    assert runner.ran("git", "merge", "--abort")
    assert not runner.ran("npm")
    assert not runner.ran(*_RESTART)
    assert not _marker_exists(apply_repo)


def test_re_applying_a_rolled_back_merge_refuses_instead_of_claiming_success(
    apply_repo: Path,
) -> None:
    # The rollback is a *forward revert*, so the reverted merge stays an
    # ancestor of HEAD. Without the guard, a re-run skips the merge, sees an
    # empty rollback_to..HEAD diff, reports "nothing live needed to change",
    # exits 0 and writes a version-history line for an update the tree does not
    # contain -- and the documented post-rollback retry is exactly a re-run.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("git", "merge-base", "--is-ancestor"), _Result(returncode=0))
    runner.respond(("git", "diff", "--no-renames"), _Result(stdout=""))
    runner.respond(
        ("git", "log", "--format=%s"),
        _Result(stdout="Roll back update apply (restore to abc123def456)\n"),
    )

    with pytest.raises(update_runtime.ApplyPreconditionError) as raised:
        _apply(
            runner,
            _FakeHttp(_all_healthy),
            _FakeSpawner(),
            apply_repo,
            target_ref="minds-v0.4.2",
        )

    assert "rolled back" in str(raised.value)
    assert not (apply_repo / "docs/VERSION_HISTORY.md").exists()
    assert not runner.ran("uv", "run", "--no-sync", "env-converge")
    assert not _marker_exists(apply_repo)


_ROLLBACK_OF_TARGET = "0123456789abcdef0123456789abcdef01234567"


def _log_record(
    sha: str, subject: str, body: str = "", rolled_back_update: str = ""
) -> str:
    """One commit as ``pending_update_rollbacks`` asks ``git log`` to print it."""
    return f"{sha}\x00{subject}\x00{rolled_back_update}\x00{body}\x1e\n"


def _merge_ref_carries_an_update_rollback(
    runner: _RecordingRunner, *newer_commits: str
) -> None:
    """Shape git's answers as for a merge ref whose history carries an update's
    rollback, under ``newer_commits`` (log records, newest first)."""
    runner.respond(
        ("git", "log", "--topo-order"),
        _Result(
            stdout="".join(newer_commits)
            + _log_record(
                _ROLLBACK_OF_TARGET,
                "Roll back update apply (restore to abc123def456)",
                rolled_back_update="minds-v0.4.1",
            )
        ),
    )


def test_a_merge_that_leaves_an_update_rolled_back_is_refused(
    apply_repo: Path,
) -> None:
    # After a rollback (a forward revert) git counts that update's content as already
    # merged, so a worker pass that plainly merges -- the same release or a newer one --
    # lands only what the target changed since; the apply would probe the old release
    # plus a few files, see it healthy, and record the update as landed. The apply
    # refuses instead, naming the rollback commit the worker must revert first.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    _merge_ref_carries_an_update_rollback(runner, _log_record("1" * 40, "Tidy a note"))

    with pytest.raises(update_runtime.ApplyPreconditionError) as raised:
        _apply(
            runner,
            _FakeHttp(_all_healthy),
            _FakeSpawner(),
            apply_repo,
            target_ref="minds-v0.4.2",
        )

    assert f"git revert --no-edit {_ROLLBACK_OF_TARGET[:12]}" in str(raised.value)
    assert not runner.ran("git", "merge")
    assert not _marker_exists(apply_repo)


def test_a_merge_that_reverts_the_rollback_first_is_applied(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    _merge_ref_carries_an_update_rollback(
        runner,
        _log_record(
            "2" * 40,
            'Revert "Roll back update apply (restore to abc123def456)"',
            f"This reverts commit {_ROLLBACK_OF_TARGET}.\n",
        ),
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert runner.ran("git", "merge")
    # The worker's revert is on the merge ref, not yet on HEAD.
    assert [
        argv[-1] for argv in runner.argvs_starting("git", "log", "--topo-order")
    ] == [f"minds-v0.4.2..{_MERGE_REF}"]


def test_an_updates_landing_asks_the_machine_before_it_merges_or_writes_its_marker(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    seen_when_asked: list[tuple[str, bool, bool]] = []

    def require_machine(target_ref: str) -> None:
        seen_when_asked.append(
            (target_ref, runner.ran("git", "merge"), _marker_exists(apply_repo))
        )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
        require_machine=require_machine,
    )

    assert code == 0
    assert seen_when_asked == [("minds-v0.4.2", False, False)]


def test_a_machine_that_does_not_take_the_releases_doorway_stops_the_landing_untouched(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    def require_machine(target_ref: str) -> None:
        raise update_machine.MachineUpdateStoppedError(
            f"the machine did not take {target_ref}"
        )

    with pytest.raises(update_runtime.ApplyPreconditionError) as raised:
        _apply(
            runner,
            _FakeHttp(_all_healthy),
            _FakeSpawner(),
            apply_repo,
            target_ref="minds-v0.4.2",
            require_machine=require_machine,
        )

    assert "did not take minds-v0.4.2" in str(raised.value)
    assert not runner.ran("git", "merge")
    assert not runner.ran("mngr", "stop")
    assert not _marker_exists(apply_repo)


def test_a_landing_that_is_no_update_asks_nothing_of_the_machine(
    apply_repo: Path,
) -> None:
    """The careful flow for a critical app lands the workspace's own work, which names no release."""
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    asked: list[str] = []

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        ff_only=False,
        require_machine=asked.append,
    )

    assert code == 0
    assert asked == []


def test_an_apply_that_resumes_an_interrupted_one_does_not_ask_the_machine_again(
    apply_repo: Path,
) -> None:
    _plant_marker(apply_repo, phase=update_apply_contract.PHASE_STARTED)
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    asked: list[str] = []

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
        require_machine=asked.append,
    )

    assert code == 0
    assert runner.ran("git", "merge")
    assert asked == []


def _rolled_back_update(message: str) -> str:
    """The release a rollback commit's message records, as git reads its trailers."""
    trailers = subprocess.run(
        ["git", "interpret-trailers", "--parse"],
        input=message,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    key = f"{update_apply._ROLLED_BACK_UPDATE_TRAILER}: "
    return next(
        (line[len(key) :] for line in trailers.splitlines() if line.startswith(key)),
        "",
    )


@pytest.mark.parametrize("target_ref", ["minds-v0.4.2", None])
def test_a_failed_apply_records_the_release_it_rolled_back_only_for_an_update(
    apply_repo: Path, target_ref: str | None
) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref=target_ref,
    )

    assert code == 2
    [commit] = runner.argvs_starting("git", "commit", "--no-verify")
    assert _rolled_back_update(commit[commit.index("-m") + 1]) == (target_ref or "")


class _UpdateHistory:
    """A real repo whose history is built the way update-self passes build one: releases
    tagged on an upstream line, landed as ``update-self:`` merges, and rolled back as
    forward reverts under the apply's rollback subject."""

    def __init__(self, tmp_path: Path) -> None:
        self.repo = _make_real_repo(tmp_path)
        self.local = _git_in(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
        _git_in(self.repo, "branch", "upstream")

    def release(self, tag: str) -> None:
        """Tag a release on the upstream line that adds the file ``<tag>.txt``."""
        _git_in(self.repo, "checkout", "-q", "upstream")
        (self.repo / f"{tag}.txt").write_text(f"{tag}\n")
        _git_in(self.repo, "add", "-A")
        _git_in(self.repo, "commit", "-q", "-m", f"release {tag}")
        _git_in(self.repo, "tag", tag)
        _git_in(self.repo, "checkout", "-q", self.local)

    def land(self, ref: str, subject: str | None = None) -> None:
        _git_in(
            self.repo,
            "merge",
            "-q",
            "--no-ff",
            "-m",
            subject or f"update-self: merge upstream template ({ref})",
            ref,
        )

    def roll_back(
        self, rolled_back_update: str | None, restore_to: str | None = None
    ) -> str:
        """Put the tree back to ``restore_to`` (default: the first parent of the merge
        at HEAD) and commit it the way the apply does, recording ``rolled_back_update``
        as the release it rolled back (None: no record, as a rollback of an app change,
        or of an update before the apply recorded one, has); return the commit."""
        restore_to = restore_to or _git_in(self.repo, "rev-parse", "HEAD^1")
        _git_in(self.repo, "read-tree", "-u", "--reset", restore_to)
        update_apply._commit_rollback(
            self.repo,
            update_runtime.Runner(),
            restore_to,
            "Apply failed",
            rolled_back_update=rolled_back_update,
        )
        return _head_sha(self.repo)

    def revert(self, sha: str) -> str:
        _git_in(self.repo, "revert", "--no-edit", sha)
        return _head_sha(self.repo)

    def pending_rollbacks(
        self, target: str, capsys: pytest.CaptureFixture[str]
    ) -> list[str]:
        """What the worker reference's first step reads: ``pending-rollbacks``."""
        capsys.readouterr()
        code = update_self.main(
            ["pending-rollbacks", "--target", target, "--repo-root", str(self.repo)]
        )
        assert code == 0
        return capsys.readouterr().out.split()

    def commit(self, rel: str, message: str) -> str:
        """Commit a local change that writes ``rel``; return the commit."""
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{message}\n")
        _git_in(self.repo, "add", "-A")
        _git_in(self.repo, "commit", "-q", "-m", message)
        return _head_sha(self.repo)

    def changed(self, base: str, ref: str) -> list[str]:
        """The files ``ref`` changed since its fork from ``base``, as the footprint reads a range."""
        diff = _git_in(self.repo, "diff", "--name-only", f"{base}...{ref}")
        return sorted(update_self._list_names(diff))

    def footprint_ranges(
        self, target: str, capsys: pytest.CaptureFixture[str]
    ) -> dict[str, str]:
        capsys.readouterr()
        code = update_self.main(
            ["footprint-ranges", "--target", target, "--repo-root", str(self.repo)]
        )
        assert code == 0, capsys.readouterr().err
        return json.loads(capsys.readouterr().out)


# An update's rollback records the release it rolled back; one made before the apply
# recorded it is recognised by the history it undid instead.
_IS_RECORDED = pytest.mark.parametrize(
    "is_recorded", [True, False], ids=["recorded", "unrecorded"]
)


@_IS_RECORDED
@pytest.mark.parametrize("target", ["minds-v1", "minds-v2"])
def test_an_updates_rollback_is_reverted_before_a_retry_or_a_newer_release(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
    is_recorded: bool,
) -> None:
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    rollback = history.roll_back("minds-v1" if is_recorded else None)
    history.release("minds-v2")

    pending = history.pending_rollbacks(target, capsys)

    assert pending == [rollback]
    # Following the worker reference: revert each, then merge. The rolled-back
    # release's content is back; without the revert the merge would leave it out.
    for sha in pending:
        history.revert(sha)
    history.land(target)
    assert (history.repo / "minds-v1.txt").exists()


def test_a_rollback_an_earlier_retry_already_reverted_is_left_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # v1's retry reverted v1's rollback and landed; reverting that rollback again is
    # an empty revert, which stops the worker on an error.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    history.revert(history.roll_back("minds-v1"))
    history.release("minds-v2")

    assert history.pending_rollbacks("minds-v2", capsys) == []


def test_every_unreverted_rollback_is_listed_newest_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A pass whose guide predates this step landed v2 over v1's rollback, and v2 was
    # rolled back too; a later retry that undid only the newest still leaves v1's.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    older = history.roll_back("minds-v1")
    history.release("minds-v2")
    history.land("minds-v2")
    newer = history.roll_back("minds-v2")
    history.release("minds-v3")

    assert history.pending_rollbacks("minds-v3", capsys) == [newer, older]

    history.revert(newer)
    assert history.pending_rollbacks("minds-v3", capsys) == [older]


def test_a_reverted_revert_puts_the_rollback_back_in_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    rollback = history.roll_back("minds-v1")
    history.revert(history.revert(rollback))
    history.release("minds-v2")

    assert history.pending_rollbacks("minds-v2", capsys) == [rollback]


@_IS_RECORDED
def test_a_failed_retry_of_a_release_already_in_history_is_still_an_updates_rollback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], is_recorded: bool
) -> None:
    # Re-merging a release that is already in history adds no commit, so the retry
    # landed only the revert of the first rollback; its own rollback undid just that.
    history = _UpdateHistory(tmp_path)
    history.release("minds-v1")
    history.land("minds-v1")
    first = history.roll_back("minds-v1" if is_recorded else None)
    before_retry = _head_sha(history.repo)
    history.revert(first)
    second = history.roll_back(
        "minds-v1" if is_recorded else None, restore_to=before_retry
    )
    history.release("minds-v2")

    assert history.pending_rollbacks("minds-v2", capsys) == [second]

    history.revert(second)
    history.land("minds-v2")
    assert (history.repo / "minds-v1.txt").exists()


def _land_an_app_change(history: _UpdateHistory) -> None:
    _git_in(history.repo, "checkout", "-q", "-b", "app-edit")
    (history.repo / "app.txt").write_text("edited\n")
    _git_in(history.repo, "add", "-A")
    _git_in(history.repo, "commit", "-q", "-m", "Edit the app")
    _git_in(history.repo, "checkout", "-q", history.local)
    history.land("app-edit", subject="Merge branch 'app-edit'")


def test_a_users_rollback_of_an_app_change_is_not_an_updates_to_undo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The careful flow's rollback-last writes the same subject when the user asks for
    # an app change back; re-applying it would undo the user's own choice.
    history = _UpdateHistory(tmp_path)
    _land_an_app_change(history)
    history.roll_back(None)
    history.release("minds-v1")

    assert history.pending_rollbacks("minds-v1", capsys) == []


def test_a_rollback_that_records_an_update_is_one_whatever_history_it_undid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The record is what says a rollback is an update's; reading the history it undid
    # is only the fallback for a rollback made before the apply wrote one.
    history = _UpdateHistory(tmp_path)
    _land_an_app_change(history)
    rollback = history.roll_back("minds-v1")
    history.release("minds-v1")

    assert history.pending_rollbacks("minds-v1", capsys) == [rollback]


def test_re_applying_an_already_applied_merge_is_still_a_no_op_not_a_refusal(
    apply_repo: Path,
) -> None:
    # The other side of the same guard: a merge that landed and stayed landed
    # has no rollback commit on top, so a re-run (e.g. after a kill between the
    # marker clear and the ledger write) still completes the bookkeeping.
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(("git", "merge-base", "--is-ancestor"), _Result(returncode=0))
    runner.respond(("git", "diff", "--no-renames"), _Result(stdout=""))
    runner.respond(
        ("git", "log", "--format=%s"), _Result(stdout="version history: x\n")
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert not runner.ran("git", "merge", "--ff-only")
    assert (
        "updated to minds-v0.4.2"
        in (apply_repo / "docs/VERSION_HISTORY.md").read_text()
    )


def test_apply_dirty_tree_refuses_before_touching_anything(apply_repo: Path) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("git", "status", "--porcelain"), _Result(stdout=" M foo\n"))

    with pytest.raises(update_runtime.ApplyPreconditionError):
        _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert not runner.ran("git", "merge")


def test_apply_unresolvable_merge_ref_leaves_no_marker_behind(
    apply_repo: Path,
) -> None:
    # A ref merge-base cannot resolve (a typo'd --merge-ref) is a precondition
    # failure -- and "nothing changed" must include the marker: one left behind
    # would show the "update interrupted" banner and block other applies until
    # a needless recover.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(
        ("git", "merge-base", "--is-ancestor"),
        _Result(returncode=128, stderr="fatal: not a valid object name"),
    )

    with pytest.raises(update_runtime.ApplyPreconditionError):
        _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert not runner.ran("git", "merge", "--ff-only")
    assert not _marker_exists(apply_repo)


# apply: bundle stamps


def _frontend_manifest(bundle: update_frontend_layout.FrontendBundle) -> dict:
    return json.loads(
        (_WORKSPACE_ROOT / bundle.frontend_dir / "package.json").read_text()
    )


def _npm_workspace_dirs_by_name() -> dict[str, str]:
    return {
        json.loads((_WORKSPACE_ROOT / package / "package.json").read_text())[
            "name"
        ]: package
        for package in _npm_workspace_packages()
    }


@pytest.mark.parametrize("bundle", _LAYOUT.bundles, ids=lambda bundle: bundle.app)
def test_a_bundles_stamp_covers_every_workspace_library_it_compiles_in(
    bundle: update_frontend_layout.FrontendBundle,
) -> None:
    """A library the stamp leaves out can change under a worker's bundle without the apply
    seeing it, and the apply would install that stale bundle as if it were the merged source."""
    manifest = _frontend_manifest(bundle)
    dirs_by_name = _npm_workspace_dirs_by_name()
    compiled_in = {
        dirs_by_name[name]
        for section in ("dependencies", "devDependencies")
        for name in manifest.get(section, {})
        if name in dirs_by_name
    }
    stamped_dirs = {
        os.path.normpath(os.path.join(bundle.frontend_dir, path))
        for path in bundle.stamped_paths
    }
    assert compiled_in - stamped_dirs == set()


def test_a_worker_bundle_whose_merged_build_writes_no_stamp_is_not_trusted(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    """A merged ``postbuild`` that writes no stamp the apply can read says neither where the
    bundle goes nor what to check the worker's against, so the apply builds live rather than
    install the others and leave that one unserved."""
    chat_manifest = apply_repo / _CHAT_BUNDLE.frontend_dir / "package.json"
    manifest = json.loads(chat_manifest.read_text())
    manifest["scripts"]["postbuild"] = "node scripts/stamp.js"
    chat_manifest.write_text(json.dumps(manifest))
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=_make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH),
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    assert "postbuild writes no stamp" in capsys.readouterr().err
    # The others the build stamped are still verified against the merged source.
    assert _installed_stamp(apply_repo) == _FRONTEND_TREE_HASH


def test_a_worker_tree_that_is_the_served_checkout_is_built_live_not_copied_over_itself(
    apply_repo: Path, capsys
) -> None:
    """The served bundles can still match the merged source (a change to the shared tooling
    leaves every stamped tree as it was), and installing them from where they already are
    would delete each before copying it."""
    _write_bundle(apply_repo, _FRONTEND_TREE_HASH)
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=apply_repo,
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    assert "is the served checkout itself" in capsys.readouterr().err
    assert _bundle_exists(apply_repo)


def test_a_critical_app_whose_bundle_cannot_be_located_is_still_in_the_rollback(
    apply_repo: Path,
) -> None:
    """The live build rebuilds a bundle the apply cannot locate like any other, so its
    critical app is restarted and probed on a rollback all the same."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    chat_manifest = apply_repo / _CHAT_BUNDLE.frontend_dir / "package.json"
    manifest = json.loads(chat_manifest.read_text())
    manifest["scripts"]["postbuild"] = "node scripts/stamp.js"
    chat_manifest.write_text(json.dumps(manifest))
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.programs == ["chat", "system_interface"]


def _commit_all(repo: Path, message: str) -> None:
    _git_in(repo, "add", "-A")
    _git_in(
        repo,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "-m",
        message,
    )


def _stamps_the_builds_write(repo: Path) -> dict[str, str]:
    """Run each frontend's real ``postbuild`` and read back the stamp it wrote."""
    stamps = {}
    for bundle in update_frontend_layout.read_frontend_layout(repo).bundles:
        (repo / bundle.static_dir).mkdir(parents=True, exist_ok=True)
        postbuild = _frontend_manifest(bundle)["scripts"]["postbuild"]
        subprocess.run(
            ["sh", "-c", postbuild], cwd=repo / bundle.frontend_dir, check=True
        )
        stamps[bundle.app] = (
            (repo / bundle.static_dir / update_layout.BUNDLE_STAMP_FILENAME)
            .read_text()
            .strip()
        )
    return stamps


def _expected_stamps(repo: Path) -> dict[str, str | None]:
    expected: dict[str, str | None] = {}
    for bundle in update_frontend_layout.read_frontend_layout(repo).bundles:
        expected[bundle.app] = update_apply._expected_frontend_tree_hash(
            repo, update_runtime.Runner(), bundle
        )
    return expected


def test_the_apply_expects_the_stamp_each_build_writes_and_sees_a_library_change(
    tmp_path: Path,
) -> None:
    """The apply's expectation is the build's own stamp, so a chat bundle built before a change to
    the dictation library only the chat compiles in no longer passes for the merged source."""
    repo = tmp_path / "repo"
    _copy_npm_workspace(repo)
    for directory in _LAYOUT.library_dirs:
        (repo / directory / "src").mkdir(parents=True)
        (repo / directory / "src" / "index.ts").write_text("export {};\n")
    (repo / update_layout.NPM_LOCKFILE).write_text("{}\n")
    _git_in(tmp_path, "init", "-q", str(repo))
    _commit_all(repo, "base")
    before = _expected_stamps(repo)
    assert before == _stamps_the_builds_write(repo)

    (repo / "system/libs/workspace_voice/src/index.ts").write_text(
        "export const changed = true;\n"
    )
    _commit_all(repo, "voice change")
    after = _expected_stamps(repo)

    assert after == _stamps_the_builds_write(repo)
    assert [app for app in after if after[app] != before[app]] == ["chat"]


# apply: worker bundle


def test_apply_installs_the_workers_bundles_instead_of_building(
    apply_repo: Path, tmp_path: Path
) -> None:
    worker_tree = _make_worker_tree(tmp_path, stamp=None)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    # The worker's validated artifacts are installed as-is; no live build runs.
    assert not runner.ran("npm", "run", "build")
    for bundle in _LAYOUT.bundles:
        installed = (
            apply_repo / bundle.static_dir / "assets" / _ASSET_NAME
        ).read_text()
        assert installed == "console.log('worker');"


def test_an_installed_worker_bundle_is_stamped_no_earlier_than_the_apply(
    apply_repo: Path, tmp_path: Path
) -> None:
    # ensure-frontends reads a stamp older than the apply's mngr-assets fetch or its
    # merge as stale, so a stamp keeping the worker's build time would have the live
    # workspace's next gate rebuild every bundle the worker already built.
    worker_tree = _make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH)
    for bundle in _LAYOUT.bundles:
        stamp = worker_tree / bundle.static_dir / update_layout.BUNDLE_STAMP_FILENAME
        os.utime(stamp, (1_000, 1_000))
    applied_from = time.time() - 1

    code = _apply(
        _verifiable_runner(_FRONTEND_DIFF, apply_repo),
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    for bundle in _LAYOUT.bundles:
        stamp = apply_repo / bundle.static_dir / update_layout.BUNDLE_STAMP_FILENAME
        assert stamp.stat().st_mtime >= applied_from


def test_apply_falls_back_to_a_live_build_when_the_worker_tree_built_nothing(
    apply_repo: Path, tmp_path: Path
) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=tmp_path / "not-built",
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")


def test_apply_builds_live_when_the_worker_tree_lacks_one_of_the_bundles(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    # The bundles are built together from one tree, so the others are not installed
    # over a missing chat bundle nothing vouches for: one live build emits them all.
    worker_tree = _make_worker_tree(tmp_path, stamp=None)
    shutil.rmtree(worker_tree / _CHAT_BUNDLE.static_dir)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    err = capsys.readouterr().err
    assert f"the worker's chat bundle at {worker_tree / _CHAT_BUNDLE.static_dir}" in err
    assert "holds no built bundle" in err


_FRONTEND_TREE_HASH = "f1e2d3c4b5a6978877665544332211ffeeddccbb"


def _make_worker_tree(
    tmp_path: Path,
    stamp: str | None,
    bundles: Sequence[update_frontend_layout.FrontendBundle] = _LAYOUT.bundles,
) -> Path:
    """A worker's checkout holding every app's built bundle where its own build writes it."""
    worker_tree = tmp_path / "worker"
    for bundle in bundles:
        static = worker_tree / bundle.static_dir
        (static / "assets").mkdir(parents=True)
        (static / "index.html").write_text(
            f'<!doctype html><script type="module" src="/assets/{_ASSET_NAME}"></script>'
        )
        (static / "assets" / _ASSET_NAME).write_text("console.log('worker');")
        if stamp is not None:
            (static / update_layout.BUNDLE_STAMP_FILENAME).write_text(stamp + "\n")
    return worker_tree


def _verifiable_runner(name_status: str, repo_root: Path) -> _RecordingRunner:
    """An apply runner whose git can resolve the merged tree's frontend hashes,
    so bundle stamps are actually compared (and whose emulated build stamps
    its output like the real postbuild step)."""
    runner = _apply_runner(name_status, repo_root)
    runner.respond(
        ("git", "rev-parse", "HEAD:./"), _Result(stdout=_FRONTEND_TREE_HASH + "\n")
    )
    runner.build_stamp = _FRONTEND_TREE_HASH
    return runner


def _installed_asset(repo_root: Path) -> str:
    return (repo_root / _SHELL_BUNDLE.static_dir / "assets" / _ASSET_NAME).read_text()


def _add_frontend_app(
    repo_root: Path, app: str
) -> update_frontend_layout.FrontendBundle:
    """Add an app to the tree's npm workspace as a release or a pass would: a frontend that
    compiles in the UI library and whose ``postbuild`` stamps the bundle its server serves."""
    root_manifest = repo_root / npm_workspace.NPM_ROOT_MANIFEST
    manifest = json.loads(root_manifest.read_text())
    manifest["workspaces"].append(f"apps/{app}/frontend")
    root_manifest.write_text(json.dumps(manifest))
    frontend = repo_root / update_layout.APPS_DIR / app / "frontend"
    frontend.mkdir(parents=True)
    stamp = f"../src/{app}/static/.source-tree-hash"
    (frontend / "package.json").write_text(
        json.dumps(
            {
                "name": f"{app}-frontend",
                "scripts": {
                    "build": "tsc --noEmit && vite build",
                    "postbuild": f"git rev-parse HEAD:./ HEAD:../../../libs/workspace_ui "
                    f"HEAD:../../../package-lock.json > {stamp} 2>/dev/null || rm -f {stamp}",
                },
                "dependencies": {"@imbue/workspace-ui": "0.1.0"},
            }
        )
    )
    return next(
        bundle
        for bundle in update_frontend_layout.read_frontend_layout(repo_root).bundles
        if bundle.app == app
    )


def test_an_app_no_list_names_is_installed_copied_aside_and_verified(
    apply_repo: Path, tmp_path: Path
) -> None:
    """The bundles are read off the merged tree, so an app this code has never named is handled
    like every other; one it missed would fall back to a live build that a workspace short on
    memory can lose."""
    added = _add_frontend_app(apply_repo, "added_app")
    _write_bundle(apply_repo)
    layout = update_frontend_layout.read_frontend_layout(apply_repo)
    worker_tree = _make_worker_tree(
        tmp_path, stamp=_FRONTEND_TREE_HASH, bundles=layout.bundles
    )
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply_keeping_the_rollback_point(
        runner, apply_repo, worker_tree=worker_tree
    )

    assert code == 0
    assert not runner.ran("npm", "run", "build")
    assert (
        apply_repo / added.static_dir / "assets" / _ASSET_NAME
    ).read_text() == "console.log('worker');"
    record = _rollback_point(apply_repo)
    assert record is not None
    assert added.snapshot_name in {snapshot.name for snapshot in record.snapshots}


def test_a_stale_bundle_of_an_app_no_list_names_is_rebuilt_live(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    added = _add_frontend_app(apply_repo, "added_app")
    _write_bundle(apply_repo)
    layout = update_frontend_layout.read_frontend_layout(apply_repo)
    worker_tree = _make_worker_tree(
        tmp_path, stamp=_FRONTEND_TREE_HASH, bundles=layout.bundles
    )
    (worker_tree / added.static_dir / update_layout.BUNDLE_STAMP_FILENAME).write_text(
        "0000000000000000000000000000000000000000\n"
    )
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    assert f"the worker's added_app bundle at {worker_tree / added.static_dir}" in (
        capsys.readouterr().err
    )
    assert _installed_stamp(apply_repo) == _FRONTEND_TREE_HASH


def test_a_verified_worker_bundle_is_installed_without_the_npm_refresh(
    apply_repo: Path, tmp_path: Path
) -> None:
    # Installing the worker's bundle is a plain copy that needs no
    # node_modules, so with a manifest change in the plan the `npm ci` --
    # the slowest, most memory-hungry step, and one whose shed rolls the
    # whole update back -- is dead work on the critical path and must not run.
    worker_tree = _make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH)
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert not runner.ran("npm", "ci")
    assert not runner.ran("npm", "run", "build")
    assert _installed_asset(apply_repo) == "console.log('worker');"


def _apply_worker_bundles_over_an_older_install(
    apply_repo: Path, tmp_path: Path, runner: _RecordingRunner
) -> int:
    """Apply the worker's bundles for a merge whose lockfile added a dependency the
    live install lacks."""
    _install_from_an_older_lockfile(
        apply_repo / update_layout.NPM_ROOT_DIR / "node_modules"
    )
    return _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=_make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH),
        target_ref="minds-v0.4.2",
    )


def test_a_worker_bundle_apply_brings_the_live_install_up_to_the_lockfile_after_landing(
    apply_repo: Path, tmp_path: Path
) -> None:
    # Installing the worker's bundles skips the pre-build `npm ci`, so the install
    # catches up with the moved lockfile once the update is live and recorded, as an
    # expendable step, and the next build in this tree has every dependency.
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)
    runner.on_command = _npm_ci_installs(
        apply_repo / update_layout.NPM_ROOT_DIR, _LEFT_PAD | _QUERY_CORE
    )

    code = _apply_worker_bundles_over_an_older_install(apply_repo, tmp_path, runner)

    assert code == 0
    assert _installed_asset(apply_repo) == "console.log('worker');"
    assert not runner.ran("npm", "run", "build")
    assert runner.argvs_starting("npm") == [["npm", "ci"]]
    assert runner.calls.index(["npm", "ci"]) > runner.calls.index(
        ["uv", "run", "--no-sync", "env-converge", "upgrade"]
    )
    assert ["sh", "-c", "expendable-tag", "sh", "npm", "ci"] in runner.raw_calls


def test_a_failed_install_after_landing_leaves_the_update_applied(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    # The update is live and serving the worker's bundles by then, so an install that
    # fails (no registry, a shed) is a warning for the lead, never a rollback.
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)
    runner.respond(("npm", "ci"), _Result(returncode=1, stderr="npm ERR! network"))

    code = _apply_worker_bundles_over_an_older_install(apply_repo, tmp_path, runner)

    assert code == 0
    assert _installed_asset(apply_repo) == "console.log('worker');"
    err = capsys.readouterr().err
    assert "reinstalling it failed" in err
    assert "rolling back" not in err


def test_a_build_into_a_tree_with_no_node_modules_installs_first(
    apply_repo: Path,
) -> None:
    # The reported apply failure: neither package.json nor package-lock.json merged,
    # so the npm refresh was skipped by the manifest rule -- into a tree that had no
    # node_modules at all. The build then died with `sh: 1: tsc: not found` and the
    # whole update rolled back. Whether the manifest changed says nothing about
    # whether the dependencies are there.
    shutil.rmtree(apply_repo / update_layout.NPM_ROOT_DIR / "node_modules")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert runner.ran("npm", "ci")
    assert runner.ran("npm", "run", "build")


def test_a_build_over_installed_node_modules_skips_the_refresh(
    apply_repo: Path,
) -> None:
    # The refresh is the slowest, most memory-hungry step of the apply, and shedding
    # it rolls the whole update back -- so a tree that already has its dependencies,
    # with no manifest change to act on, must not pay for it.
    npm_root = apply_repo / update_layout.NPM_ROOT_DIR
    _write_npm_lockfile(npm_root, _LEFT_PAD | _QUERY_CORE)
    _finish_npm_install(npm_root / "node_modules", _LEFT_PAD | _QUERY_CORE)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not runner.ran("npm", "ci")
    assert runner.ran("npm", "run", "build")


def test_a_build_over_an_install_from_an_older_lockfile_installs_first(
    apply_repo: Path,
) -> None:
    # A finished install can still lag its lockfile (an earlier worker-bundle apply
    # skipped `npm ci` over a merge that added a dependency); a build over it misses
    # that dependency.
    npm_root = apply_repo / update_layout.NPM_ROOT_DIR
    _install_from_an_older_lockfile(npm_root / "node_modules")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.on_command = _npm_ci_installs(npm_root, _LEFT_PAD | _QUERY_CORE)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    # Once, before the build: the install it leaves matches, so nothing reinstalls
    # after landing.
    assert runner.argvs_starting("npm") == [["npm", "ci"], ["npm", "run", "build"]]


_OLDER_LEFT_PAD = {
    "node_modules/left-pad": {
        "version": "1.2.0",
        "resolved": "https://registry.npmjs.org/left-pad/-/left-pad-1.2.0.tgz",
    }
}

# npm skips another platform's builds, whether optional for everything or only for
# the dev tree's optional half.
_OTHER_PLATFORM_BUILDS = {
    "node_modules/@esbuild/darwin-arm64": {"version": "0.25.0", "optional": True},
    "node_modules/fsevents": {"version": "2.3.3", "devOptional": True},
}

# A dependency hoisting could not share, installed under one workspace member.
_MEMBER_LOCAL = {
    "apps/chat/frontend/node_modules/left-pad": {
        "version": "1.1.0",
        "resolved": "https://registry.npmjs.org/left-pad/-/left-pad-1.1.0.tgz",
    }
}

_MEMBER_LINK = {
    "node_modules/chat-frontend": {"resolved": "apps/chat/frontend", "link": True}
}

_MEMBER_PACKAGE = {"apps/chat/frontend": {"name": "chat-frontend", "version": "0.0.0"}}


@pytest.mark.parametrize(
    ("lockfile", "installed", "is_stale"),
    [
        pytest.param(_LEFT_PAD, _LEFT_PAD, False, id="installed-from-this-lockfile"),
        pytest.param(
            _LEFT_PAD | _QUERY_CORE, _LEFT_PAD, True, id="lacks-an-added-dependency"
        ),
        pytest.param(_LEFT_PAD, _OLDER_LEFT_PAD, True, id="holds-an-older-version"),
        pytest.param(
            _LEFT_PAD | _OTHER_PLATFORM_BUILDS,
            _LEFT_PAD,
            False,
            id="skipped-another-platforms-builds",
        ),
        pytest.param(
            _LEFT_PAD | _MEMBER_LOCAL, _LEFT_PAD, True, id="lacks-a-member-local-one"
        ),
        pytest.param(
            _LEFT_PAD | _MEMBER_LINK | _MEMBER_PACKAGE,
            _LEFT_PAD | _MEMBER_LINK,
            False,
            id="links-the-workspace-members",
        ),
        # The check runs after the update has landed, where it must not raise.
        pytest.param(
            _LEFT_PAD,
            {"node_modules/left-pad": "1.3.0"},
            True,
            id="records-an-entry-it-cannot-read",
        ),
        pytest.param(
            _LEFT_PAD | {"node_modules/odd": "1.0.0"},
            _LEFT_PAD,
            False,
            id="asks-for-an-entry-it-cannot-read",
        ),
    ],
)
def test_an_install_is_stale_when_it_lags_its_lockfile(
    tmp_path: Path,
    lockfile: Mapping[str, object],
    installed: Mapping[str, object],
    is_stale: bool,
) -> None:
    _write_npm_lockfile(tmp_path, lockfile)
    _finish_npm_install(tmp_path / "node_modules", installed)

    assert update_apply._is_npm_install_stale(tmp_path) is is_stale


def test_a_stale_worker_bundle_falls_back_to_a_refreshed_live_build(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    # A worker bundle that was built from some other frontend source than
    # the merged tree's (a wrong path, an old worker's leftovers) is exactly
    # the "source updated, UI didn't" state a user once caught by eye. It must
    # never be served: the live build runs instead -- with its npm refresh,
    # since the copy-only shortcut no longer applies.
    worker_tree = _make_worker_tree(tmp_path, stamp="0" * 40)
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert runner.ran("npm", "ci")
    assert runner.ran("npm", "run", "build")
    assert _installed_asset(apply_repo) == "console.log('app');"
    err = capsys.readouterr().err
    assert "it is stale" in err
    assert "building live instead" in err


def test_a_stale_chat_bundle_rejects_the_worker_pair(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    # The bundles are built together from one tree, so they are installed only as a
    # pair: a chat bundle from another source (its stamp alone stale) means a live
    # build for both, and the note names the bundle that was rejected, not the other.
    worker_tree = _make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH)
    (
        worker_tree / _CHAT_BUNDLE.static_dir / update_layout.BUNDLE_STAMP_FILENAME
    ).write_text("0" * 40 + "\n")
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    assert _installed_asset(apply_repo) == "console.log('app');"
    chat_asset = apply_repo / _CHAT_BUNDLE.static_dir / "assets" / _ASSET_NAME
    assert chat_asset.read_text() == "console.log('app');"
    err = capsys.readouterr().err
    assert "the worker's chat bundle at" in err
    assert "it is stale" in err
    assert "the worker's system_interface bundle" not in err


def test_a_build_that_writes_only_the_shell_bundle_is_a_failure(
    apply_repo: Path, capsys
) -> None:
    # One build emits every bundle; a build that died after the shell's exits 0 with
    # index.html in place and no chat page, and the index check must catch each
    # later bundle as it does the first.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.unwritten_bundle_apps = frozenset({"chat"})

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert _bundle_exists(apply_repo)  # the pre-apply copies are back
    assert "wrote no chat bundle" in capsys.readouterr().err


def test_an_unstamped_worker_bundle_is_not_trusted_over_a_verifiable_tree(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    worker_tree = _make_worker_tree(tmp_path, stamp=None)
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert runner.ran("npm", "run", "build")
    assert "cannot be verified" in capsys.readouterr().err


def test_a_live_build_whose_bundle_does_not_match_the_merged_source_rolls_back(
    apply_repo: Path,
) -> None:
    # The exit-code check cannot tell a build that wrote the merged source's
    # bundle from one that left an older bundle in place; the stamp can.
    runner = _verifiable_runner(_FRONTEND_DIFF, apply_repo)
    runner.build_stamp = "0" * 40

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    # The pre-apply copy is back, not the mismatched build (which the
    # emulated build left in place, so the index alone cannot tell them apart).
    assert _bundle_exists(apply_repo)
    assert _installed_stamp(apply_repo) is None


def test_a_bundle_the_tree_cannot_vouch_for_is_accepted_on_the_index_alone(
    apply_repo: Path, tmp_path: Path, capsys
) -> None:
    # When git cannot resolve the merged frontend tree there is nothing to
    # compare a stamp against, and an apply must not be blocked on a read
    # failure: the pre-stamp acceptance (index.html present) is what is left.
    worker_tree = _make_worker_tree(tmp_path, stamp=None)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(
        ("git", "rev-parse", "HEAD:./"),
        _Result(returncode=128, stderr="fatal: not a tree"),
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 0
    assert not runner.ran("npm", "run", "build")
    assert _installed_asset(apply_repo) == "console.log('worker');"
    assert "cannot be verified" in capsys.readouterr().err


# apply: failure -> rollback


def test_a_step_that_cannot_be_spawned_rolls_back_and_names_the_step(
    apply_repo: Path, capsys
) -> None:
    # A forward step whose executable is not on the PATH this apply inherited
    # raises FileNotFoundError out of subprocess, not a non-zero exit. Before
    # `run_checked` caught OSError it escaped the whole forward block (which
    # catches only ApplyFailed), so the merge stayed landed with no rollback.
    # It must instead read as an ordinary failed step, named.
    runner = _apply_runner(_FRONTEND_MANIFEST_DIFF + _FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "ci"), FileNotFoundError(2, "No such file", "npm"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert not _marker_exists(apply_repo)
    assert "npm ci could not be run" in capsys.readouterr().err


def test_an_unexpected_error_in_the_forward_apply_still_rolls_back(
    apply_repo: Path, capsys
) -> None:
    # The last resort. A real one of these shipped: the staged apply read
    # `oom_tag_shell_prefix` off a pre-merge bands module too old to have it,
    # and the AttributeError escaped past the merge and the snapshots with only
    # ApplyFailed caught -- leaving the workspace half-applied with a marker and
    # no rollback. Whatever the bug, the merge must still come back out.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), AttributeError("no attribute 'boom'"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert not _marker_exists(apply_repo)
    err = capsys.readouterr().err
    assert "unexpected AttributeError" in err
    # The traceback survives the tidying, so the bug is still diagnosable --
    # under its own heading, since a traceback filed as the pre-flight boot's
    # output sends the reader to a step that never ran.
    assert "Traceback (most recent call last)" in err
    assert "--- traceback ---" in err
    assert "pre-flight boot output" not in err


def test_failed_build_rolls_back_the_merge_and_restores_the_bundle(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    # The entire merge is reverted as a forward revert commit...
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert runner.ran("git", "commit", "--no-verify")
    # ...and the emptied bundle is back, restored from the pre-apply copy
    # (the emulated build destroyed it before failing).
    assert _bundle_exists(apply_repo)
    # No restart happened forward or during recovery: the live service never
    # stopped serving known-good code.
    assert not runner.ran(*_RESTART)
    assert not _marker_exists(apply_repo)


def test_failed_preflight_never_restarts_the_live_service(apply_repo: Path) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(output="Traceback: ImportError boom", exited=True)

    def only_live_healthy(url: str) -> int | None:
        return 200 if _is_live(url) else None

    code = _apply(runner, _FakeHttp(only_live_healthy), spawner, apply_repo)

    assert code == 2
    assert not runner.ran(*_RESTART)
    assert runner.ran("git", "checkout", _ROLLBACK, "--")


def test_a_failed_preflight_reports_why_the_backend_did_not_boot(
    apply_repo: Path, capsys
) -> None:
    # The whole point of the pre-flight is that the merged code never reaches
    # the live service -- so its output is the only evidence of *why* it was
    # rejected. Without it an exit 2 is indistinguishable from a slow boot, and
    # whoever picks it up diagnoses a cause they cannot see.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(
        output=(
            "starting up\nDEBUG loading agents\nTraceback (most recent call last):\n"
            "ModuleNotFoundError: No module named 'frontmatter'\n"
        ),
        exited=True,
    )

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    # stderr gets all of it -- whoever ran the apply is looking right now.
    reported = capsys.readouterr().err
    assert "ModuleNotFoundError: No module named 'frontmatter'" in reported
    assert "DEBUG loading agents" in reported
    # The rollback commit carries only the line that names the cause, so the
    # reason survives in git history after that terminal is gone without
    # writing a backend's startup log into the repository.
    commit = runner.argvs_starting("git", "commit")[0]
    message = next(arg for arg in commit if "auto-reverted" in arg)
    assert "ModuleNotFoundError: No module named 'frontmatter'" in message
    assert "DEBUG loading agents" not in message
    assert "starting up" not in message


def test_a_preflight_that_cannot_be_launched_reads_as_a_failed_preflight(
    apply_repo: Path, capsys
) -> None:
    # Not booting and failing to boot are the same verdict, and a console
    # script missing from the PATH the apply inherited is exactly what a tool
    # reinstall that half-succeeded leaves behind. Unguarded it is an OSError
    # out of subprocess, past the merge and the snapshots.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(spawn_error=FileNotFoundError(2, "No such file", "mngr"))

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    # Never restarted, like any other rejected pre-flight, and rolled back.
    assert not runner.ran(*_RESTART)
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert "could not be launched" in capsys.readouterr().err


def test_a_failed_preflight_that_produced_no_output_says_so(
    apply_repo: Path, capsys
) -> None:
    # A silent failure is itself a finding (the tool never got far enough to
    # log), and must not read as "the output was dropped again".
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        _FakeSpawner(exited=True),
        apply_repo,
    )

    assert "wrote nothing at all" in capsys.readouterr().err


def _append_shed_record(pid: int) -> None:
    """Record the memory guard stopping ``pid`` through its after-kill hook's own writer."""
    append_shed_record(
        pid=pid,
        comm="system-interface",
        agent_name=None,
        is_worker=None,
        vm_rss_kib=156744,
    )


@dataclass
class _ShedBootSpawner(_FakeSpawner):
    """Every boot dies at once, and the memory guard's ledger records stopping the one with ``shed_pid_offset``."""

    shed_pid_offset: int = 0

    def spawn(
        self, argv: Sequence[str], cwd: str, env: dict, output_path: Path
    ) -> _FakeSpawned:
        spawned = super().spawn(argv, cwd, env, output_path)
        _append_shed_record(spawned.pid + self.shed_pid_offset)
        return spawned


def test_a_preflight_boot_the_memory_guard_stopped_is_named_as_a_memory_failure(
    apply_repo: Path, capsys
) -> None:
    # A boot the guard stops writes nothing, so without the guard's own record the lead
    # has only "wrote nothing at all" to judge the retry by.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _ShedBootSpawner(exited=True, shed_pid_offset=0)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    err = capsys.readouterr().err
    assert (
        "merged backend failed to boot in a pre-flight check: the memory guard stopped it for "
        "lack of memory" in err
    )
    assert "(it held 153 MiB), so free memory before a retry" in err


def test_a_preflight_boot_that_died_while_the_guard_stopped_something_else_is_not_blamed_on_memory(
    apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _ShedBootSpawner(exited=True, shed_pid_offset=1)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    err = capsys.readouterr().err
    assert "memory guard" not in err
    assert "wrote nothing at all" in err


def test_a_preflight_boot_waits_for_a_guard_record_that_lands_after_it_is_seen_exiting() -> (
    None
):
    # The guard's after-kill hook runs only once the boot is gone, so its record can
    # land after the pre-flight has already seen the boot exit.
    ledger_path = update_probes.shed_ledger_path(_WORKSPACE_ROOT)
    spawner = _FakeSpawner(exited=True)

    def record_the_shed_once(_seconds: float) -> None:
        assert spawner.last is not None
        if not ledger_path.exists():
            _append_shed_record(spawner.last.pid)

    failure = update_probes.preflight(
        _WORKSPACE_ROOT,
        _FakeHttp(lambda url: None),
        spawner,
        record_the_shed_once,
        expend=list,
    )

    assert failure is not None
    assert failure.shed is not None
    assert failure.shed.resident_mib == 153


def test_preflight_output_is_tailed_to_the_interesting_end() -> None:
    # A backend that logs its way to a crash would otherwise bury the traceback
    # under startup chatter, so keep the end and say what was dropped.
    limit = update_probes._PREFLIGHT_OUTPUT_TAIL_LINES

    tailed = update_runtime.tail(
        "\n".join([f"chatter {index}" for index in range(limit + 10)] + ["the error"]),
        limit,
    )

    assert tailed.splitlines()[-1] == "the error"
    assert len(tailed.splitlines()) == limit + 1  # the omission notice
    assert "11 earlier line(s) omitted" in tailed
    assert "chatter 0" not in tailed


def test_preflight_stops_polling_once_the_backend_has_died(apply_repo: Path) -> None:
    # A backend that died on import will not become healthy, so the apply must
    # not sit out the rest of the deadline before rolling back.
    probes: list[str] = []

    def record(url: str) -> int | None:
        probes.append(url)
        return 200 if _is_live(url) else None

    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(record), _FakeSpawner(exited=True), apply_repo)

    assert code == 2
    # One pre-flight probe, not _PREFLIGHT_ATTEMPTS of them.
    assert len([url for url in probes if not _is_live(url)]) == 1


def test_preflight_drops_the_callers_agent_identity(
    apply_repo: Path, monkeypatch
) -> None:
    # The apply runs inside an agent, so its environment carries MNGR_AGENT_ID,
    # which the chat app reads as its own primary agent's id; a throwaway
    # pre-flight boot must never act as that agent (the preview flow drops it
    # for the same reason).
    monkeypatch.setenv("MNGR_AGENT_ID", "the-lead-agent-id")
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner()

    code = _apply(runner, _FakeHttp(_all_healthy), spawner, apply_repo)

    assert code == 0
    assert spawner.envs, "the pre-flight boot never spawned"
    assert all("MNGR_AGENT_ID" not in env for env in spawner.envs)


def test_failed_post_restart_health_rolls_back_and_restarts_into_known_good(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    health_by_phase = {"restarts_seen": 0}

    def responder(url: str) -> int | None:
        if not _is_live(url):
            return 200  # the pre-flight throwaway boot is healthy
        # The live service is unhealthy after the forward restart, healthy
        # again once recovery has restarted it into known-good code.
        return 200 if health_by_phase["restarts_seen"] >= 2 else 500

    def count_restarts(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            health_by_phase["restarts_seen"] += 1

    runner.on_command = count_restarts

    code = _apply(runner, _FakeHttp(responder), _FakeSpawner(), apply_repo)

    assert code == 2
    assert len(runner.argvs_starting(*_RESTART)) == 2  # forward, then recovery


# The critical apps the user can open, as a workspace tree declares them: the chat and
# the terminal, each reached at the URL its registry row names.
_CHAT_ROW_URL = "http://localhost:8010"
_TERMINAL_ROW_URL = "http://127.0.0.1:7681"


def _write_openable_app(
    repo_root: Path,
    name: str,
    *,
    is_critical: bool = True,
    is_internal: bool = False,
    program: str | None = None,
) -> None:
    """Give the tree an app the user can open (a manifest alone: the tool list reads
    only apps with a pyproject, the probes only the manifests)."""
    app_dir = repo_root / update_layout.APPS_DIR / name
    app_dir.mkdir(parents=True, exist_ok=True)
    (app_dir / update_layout.MANIFEST_FILENAME).write_text(
        f'name = "{name}"\ndisplay_name = "{name}"\n'
        f"critical = {str(is_critical).lower()}\ninternal = {str(is_internal).lower()}\n"
        + (f'program = "{program}"\n' if program is not None else "")
    )


def _write_registry(repo_root: Path, url_by_name: dict[str, str]) -> None:
    registry = repo_root / update_layout.APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        "".join(
            f'[[apps]]\nname = "{name}"\nurl = "{url}"\n\n'
            for name, url in url_by_name.items()
        )
    )


def _health_url(base: str) -> str:
    return f"{base}{update_probes.HEALTH_PATH}"


def _shell_catch_all_page(url: str) -> update_runtime.FetchedPage:
    """The shell's SPA catch-all: 200 as HTML for any path on the shell's own origin,
    an app's health route included; every other server answers as the built app does."""
    if _is_live(url):
        return update_runtime.FetchedPage(
            status=200, body="<!doctype html>", headers={"content-type": "text/html"}
        )
    return _built_app_page(url)


def test_the_apply_probes_the_health_route_of_every_critical_app_the_user_can_open(
    apply_repo: Path,
) -> None:
    """After the restart the shell's health route is polled, then the health route of
    every critical app the user can open, each at the URL its registry row names. A
    non-critical app is not held to it, nor is an internal one (the shell has its own
    probe; a sidecar is covered by the app that fronts it)."""
    _write_openable_app(apply_repo, "chat")
    _write_openable_app(apply_repo, "terminal")
    _write_openable_app(apply_repo, "files", is_critical=False)
    _write_openable_app(apply_repo, "terminal-pty", is_internal=True)
    _write_registry(
        apply_repo,
        {
            "chat": _CHAT_ROW_URL,
            "terminal": _TERMINAL_ROW_URL,
            "files": "http://localhost:8300",
            "terminal-pty": "http://127.0.0.1:7682",
        },
    )
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy)

    code = _apply(runner, http, _FakeSpawner(), apply_repo)

    assert code == 0
    assert _health_url(_CHAT_ROW_URL) in http.page_urls
    assert _health_url(_TERMINAL_ROW_URL) in http.page_urls
    assert not any(url.startswith("http://localhost:8300") for url in http.page_urls)
    assert not any(url.startswith("http://127.0.0.1:7682") for url in http.page_urls)


def test_an_unhealthy_critical_app_after_the_restart_rolls_back(
    apply_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A critical app restarts with the shell and is probed beside it: one whose
    health route does not come back fails the apply like the shell would, and the
    rollback's own probe of it (the restored tree runs it too) is what makes the
    rollback count as recovered."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    restarts = {"seen": 0}

    def page_responder(url: str) -> update_runtime.FetchedPage:
        if url == _health_url(_CHAT_ROW_URL) and restarts["seen"] < 2:
            return update_runtime.FetchedPage(status=503, body="", headers={})
        return _built_app_page(url)

    def count_restarts(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = count_restarts

    code = _apply(
        runner, _FakeHttp(_all_healthy, page_responder), _FakeSpawner(), apply_repo
    )

    assert code == 2
    assert len(runner.argvs_starting(*_RESTART)) == 2  # forward, then recovery
    assert (
        "the workspace did not settle into a healthy state after restart "
        f"(the chat app's health at {_health_url(_CHAT_ROW_URL)} answered HTTP 503)"
    ) in capsys.readouterr().err


def _settle_app(
    http: _FakeHttp,
    repo_root: Path,
    app_name: str,
    attempts: int,
) -> str | None:
    """``wait_settled`` over one app's health route alone: a healthy shell, no pid check."""
    return update_probes.wait_settled(
        http,
        repo_root,
        _RecordingRunner(repo_root=repo_root),
        _no_sleep,
        shell_url=f"{_LIVE_BASE}{update_probes.HEALTH_PATH}",
        programs=["chat"],
        app_names=[app_name],
        require_stable_pid=False,
        attempts=attempts,
    )


def test_the_instances_probe_follows_the_registry_as_the_app_re_registers(
    apply_repo: Path,
) -> None:
    """Right after the restart the chat's row still names the shell's own port (the
    chat re-registers at the end of its boot), where the shell's SPA catch-all answers
    200 as HTML. That is not the health route answering: the poll keeps re-reading the
    registry and passes once the row names the chat and it answers as JSON."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _LIVE_BASE})
    polls = {"count": 0}

    def page_responder(url: str) -> update_runtime.FetchedPage:
        polls["count"] += 1
        if polls["count"] == 3:
            _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
        return _shell_catch_all_page(url)

    http = _FakeHttp(_all_healthy, page_responder)
    (app_name,) = update_probes.read_critical_apps(apply_repo)

    assert _settle_app(http, apply_repo, app_name, attempts=10) is None
    assert http.page_urls[:3] == [_health_url(_LIVE_BASE)] * 3
    assert http.page_urls[3] == _health_url(_CHAT_ROW_URL)


def test_a_health_probe_that_never_finds_the_app_says_what_it_last_saw(
    apply_repo: Path,
) -> None:
    _write_openable_app(apply_repo, "chat")
    (app_name,) = update_probes.read_critical_apps(apply_repo)
    http = _FakeHttp(_all_healthy, _shell_catch_all_page)

    # No registry at all: the app never registered.
    failure = _settle_app(http, apply_repo, app_name, attempts=3)
    assert (
        failure
        == f"the app registry at {update_layout.APPS_REGISTRY_PATH} never listed 'chat'"
    )
    assert http.page_urls == []

    # A registry that is there but will not parse: the poll waits on it as if the
    # app had not registered, and the finding names the broken file, not a
    # registration that never happened.
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    (apply_repo / update_layout.APPS_REGISTRY_PATH).write_text("[[apps\n")
    failure = _settle_app(http, apply_repo, app_name, attempts=2)
    assert failure is not None
    assert failure.startswith(
        f"the app registry at {update_layout.APPS_REGISTRY_PATH} could not be read "
        "(TOMLDecodeError: "
    )
    assert http.page_urls == []

    # A row that stays on the shell's port: the catch-all's HTML is named as such.
    _write_registry(apply_repo, {"chat": _LIVE_BASE})
    failure = _settle_app(http, apply_repo, app_name, attempts=2)
    assert failure is not None
    assert failure.startswith(
        f"the chat app's health at {_health_url(_LIVE_BASE)} "
        "answered 200 but as 'text/html'"
    )

    # A server that does not answer at all.
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    silent = _FakeHttp(_all_healthy, lambda url: None)
    failure = _settle_app(silent, apply_repo, app_name, attempts=2)
    assert failure == (
        f"the chat app's health at {_health_url(_CHAT_ROW_URL)} did not answer"
    )


def test_read_critical_apps_reads_only_critical_apps_the_user_can_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The fixture tree already carries the shell (critical, internal) and the Screen.
    repo_root = _make_apply_repo(tmp_path)
    _write_openable_app(repo_root, "terminal")
    _write_openable_app(repo_root, "chat")
    _write_openable_app(repo_root, "files", is_critical=False)
    _write_openable_app(repo_root, "terminal-pty", is_internal=True)
    broken = repo_root / update_layout.APPS_DIR / "broken"
    broken.mkdir()
    (broken / update_layout.MANIFEST_FILENAME).write_text("name = [\n")

    apps = update_probes.read_critical_apps(repo_root)

    assert apps == ("chat", "terminal")
    assert "skipping the app at" in capsys.readouterr().err
    # A tree with no apps directory declares nothing.
    assert update_probes.read_critical_apps(tmp_path / "elsewhere") == ()


def test_read_critical_programs_holds_every_critical_program_once_the_sidecars_included(
    tmp_path: Path,
) -> None:
    # The pty sidecar is internal, so no health probe asks it anything, but it restarts with the
    # terminal and its pid is part of what "settled" means; two rows of one program are one program.
    repo_root = _make_apply_repo(tmp_path)
    _write_openable_app(repo_root, "terminal")
    _write_openable_app(repo_root, "chat")
    _write_openable_app(repo_root, "files", is_critical=False)
    _write_openable_app(
        repo_root, "terminal_pty", is_internal=True, program="terminal-pty"
    )
    _write_openable_app(repo_root, "chat_helper", is_internal=True, program="chat")

    assert update_probes.read_critical_programs(repo_root) == (
        "chat",
        "system_interface",
        "terminal",
        "terminal-pty",
    )
    assert update_probes.read_critical_programs(tmp_path / "elsewhere") == ()


def test_the_health_probe_url_follows_the_registry_row(tmp_path: Path) -> None:
    # An app with no row is not reachable yet, and a corrupt or absent registry reads
    # the same way; a row's trailing slash does not double up.
    assert update_probes.health_probe_url(tmp_path, "chat") is None
    _write_registry(
        tmp_path, {"terminal": _TERMINAL_ROW_URL, "chat": _CHAT_ROW_URL + "/"}
    )
    assert update_probes.health_probe_url(tmp_path, "terminal") == _health_url(
        _TERMINAL_ROW_URL
    )
    assert update_probes.health_probe_url(tmp_path, "chat") == _health_url(
        _CHAT_ROW_URL
    )
    (tmp_path / update_layout.APPS_REGISTRY_PATH).write_text("[[apps\n")
    assert update_probes.health_probe_url(tmp_path, "chat") is None


def test_recovery_holds_a_critical_app_to_health_where_the_restored_tree_runs_it(
    apply_repo: Path,
) -> None:
    """A rollback into a tree that declares the app is confirmed like the forward
    apply: a shell that answers over a health route that never comes back is not a
    recovery."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    def chat_never_healthy(url: str) -> update_runtime.FetchedPage:
        if url == _health_url(_CHAT_ROW_URL):
            return update_runtime.FetchedPage(status=503, body="", headers={})
        return _built_app_page(url)

    code = _apply(
        runner, _FakeHttp(_all_healthy, chat_never_healthy), _FakeSpawner(), apply_repo
    )

    assert code == 3
    assert len(runner.argvs_starting(*_RESTART)) == 2  # forward, then recovery


def test_recovery_does_not_probe_an_app_the_restored_tree_does_not_declare(
    apply_repo: Path,
) -> None:
    """Rolled back into a tree none of whose manifests declares a critical app the
    user can open, the shell's health alone confirms the recovery: the shell
    failing its own probe after the forward restart rolls the apply back, and the
    recovery counts as recovered with the chat's health route never asked."""
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    restarts = {"seen": 0}

    def shell_unhealthy_until_recovery(url: str) -> int | None:
        if _is_live(url) and restarts["seen"] < 2:
            return 500
        return 200

    def chat_never_healthy(url: str) -> update_runtime.FetchedPage:
        if url == _health_url(_CHAT_ROW_URL):
            return update_runtime.FetchedPage(status=503, body="", headers={})
        return _built_app_page(url)

    def count_restarts(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = count_restarts
    http = _FakeHttp(shell_unhealthy_until_recovery, chat_never_healthy)

    code = _apply(runner, http, _FakeSpawner(), apply_repo)

    assert code == 2
    assert len(runner.argvs_starting(*_RESTART)) == 2  # forward, then recovery
    assert _health_url(_CHAT_ROW_URL) not in http.page_urls


_PROVISIONER_DIFF = "M\tsystem/scripts/setup_system.sh\n"


def _read_provision_incomplete(repo_root: Path) -> dict:
    return json.loads(
        update_apply_contract.provision_incomplete_path(repo_root).read_text()
    )


def test_a_failed_provisioner_alone_lands_the_update_and_records_the_gap(
    apply_repo: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A failed tool install leaves the tree and services consistent, and
    # re-running the provisioner later is cheap and merge-independent -- so it
    # must not cost the whole release plus a retry through the worker. The update
    # lands, and the gap is loud: on stderr, and as a durable record for the
    # skill to act on.
    monkeypatch.setenv("MNGR_AGENT_NAME", "the-lead")
    runner = _apply_runner(_PROVISIONER_DIFF, apply_repo)
    runner.respond(("bash",), _Result(returncode=1, stderr="curl: (6) no network"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not runner.ran("git", "checkout", _ROLLBACK, "--")
    assert len(runner.argvs_starting(*_PROVISION)) == 1
    record = _read_provision_incomplete(apply_repo)
    assert "exit 1" in record["reason"] and "no network" in record["reason"]
    assert record["dri_agent"] == "the-lead"
    assert record["merge_ref"] == _MERGE_REF
    err = capsys.readouterr().err
    assert "applied with incomplete provisioning" in err
    assert f"bash {update_layout.PROVISIONER_SCRIPT}" in err
    assert not _marker_exists(apply_repo)


def test_a_hung_provisioner_is_a_named_failure_not_an_open_ended_wait(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_PROVISIONER_DIFF, apply_repo)
    runner.respond(
        ("bash",), subprocess.TimeoutExpired(cmd="bash setup_system.sh", timeout=1800)
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert "did not finish within" in _read_provision_incomplete(apply_repo)["reason"]


def test_a_provisioner_that_cannot_be_spawned_is_a_recorded_failure_not_a_crash(
    apply_repo: Path,
) -> None:
    # An OSError out of the spawn (no bash, an exec failure) used to escape the
    # forward step block, which catches only ApplyFailed: no rollback, and the
    # marker left over a half-applied tree.
    runner = _apply_runner(_PROVISIONER_DIFF, apply_repo)
    runner.respond(("bash",), FileNotFoundError("bash: not found"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert "bash: not found" in _read_provision_incomplete(apply_repo)["reason"]
    assert not _marker_exists(apply_repo)


def test_a_timed_out_provisioner_takes_its_own_children_with_it(
    tmp_path: Path,
) -> None:
    # subprocess.run's timeout kills only bash; the installer or curl it
    # spawned would run on after the apply rolled back around it. The real
    # Runner has to take the whole process group down.
    pid_file = tmp_path / "child.pid"
    script = f"sleep 60 & echo $! > {pid_file}; wait"

    with pytest.raises(subprocess.TimeoutExpired):
        update_runtime.Runner().run_process_group(
            ["bash", "-c", script], cwd=str(tmp_path), env=dict(os.environ), timeout=0.5
        )

    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"the provisioner's child {child_pid} outlived the timeout")


def test_a_clean_provisioner_run_clears_an_earlier_incomplete_record(
    apply_repo: Path,
) -> None:
    update_apply_contract.write_provision_incomplete(
        apply_repo, "an earlier failure", "someone", _MERGE_REF, lambda: 1.0
    )
    runner = _apply_runner(_PROVISIONER_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not update_apply_contract.provision_incomplete_path(apply_repo).exists()


def test_a_failed_provisioner_followed_by_a_failed_probe_still_rolls_back(
    apply_repo: Path, capsys
) -> None:
    # A load-bearing provisioner change (a node bump, a new apt dependency)
    # shows up as a failed pre-flight or probe, and that still rolls the whole
    # merge back -- with the provisioner re-run best-effort from the restored
    # tree, since its forward run may have moved global tool state. No
    # provisioning-incomplete record: the update did not land.
    runner = _apply_runner(_PROVISIONER_DIFF + _BACKEND_DIFF, apply_repo)
    runner.respond(("bash",), _Result(returncode=1, stderr="no network"))
    spawner = _FakeSpawner(output="ImportError: node too old", exited=True)

    def only_live_healthy(url: str) -> int | None:
        return 200 if _is_live(url) else None

    code = _apply(runner, _FakeHttp(only_live_healthy), spawner, apply_repo)

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    assert len(runner.argvs_starting(*_PROVISION)) == 2  # forward, then recovery
    assert not update_apply_contract.provision_incomplete_path(apply_repo).exists()
    err = capsys.readouterr().err
    assert "still counts as recovered" in err
    assert "confirmed healthy" in err


def test_the_provisioner_runs_under_the_image_builds_environment(
    apply_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An agent's HOME is /home/user at runtime; installers that follow $HOME
    # would land beside neither the checks nor the PATH the provisioner fixes
    # to /root/.local. Forward run and recovery re-run alike get the canonical
    # env, with everything else ambient preserved.
    monkeypatch.setenv("HOME", "/home/user")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    # An image built when the Dockerfile exported its pins as ENV carries the
    # image's version in every process; setup_system.sh's `:=` defaults yield
    # to it, so the merged tree's bump would reinstall the old version and pass
    # the script's own pin check. The pins are the tree's, never the caller's.
    monkeypatch.setenv("CLAUDE_CODE_VERSION", "2.1.207")
    monkeypatch.setenv("NODE_VERSION", "22.0.0")
    runner = _apply_runner(_PROVISIONER_DIFF + _BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(output="boom", exited=True)

    def only_live_healthy(url: str) -> int | None:
        return 200 if _is_live(url) else None

    code = _apply(runner, _FakeHttp(only_live_healthy), spawner, apply_repo)

    assert code == 2
    provisioner_envs = [
        env
        for argv, env in zip(runner.calls, runner.envs)
        if tuple(argv[: len(_PROVISION)]) == _PROVISION
    ]
    assert len(provisioner_envs) == 2
    for env in provisioner_envs:
        assert env is not None
        assert env["HOME"] == "/root"
        assert env["PATH"].startswith("/root/.local/bin:")
        assert env["HTTPS_PROXY"] == "http://proxy.example:3128"
        assert "CLAUDE_CODE_VERSION" not in env
        assert "NODE_VERSION" not in env
        # Both runs are forced past the provision guard. The recovery re-run lands
        # on the tree the guard's marker was written for; and that marker outlives
        # the rollback, so a retry of the same merge would otherwise skip the
        # provisioner and report UPDATED with the toolchain still rolled back.
        assert env.get("PROVISION_FORCE") == "1"


def test_provisioner_inputs_are_read_off_the_entry_point(tmp_path: Path) -> None:
    # The live re-run is keyed on the files the provisioner reads, and which
    # installers it chains is read off the script itself rather than kept in
    # a list beside it: a release that adds or retires one is read as it ships.
    scripts = tmp_path / "system" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "setup_system.sh").write_text(
        "#!/usr/bin/env bash\n"
        '. "$(dirname "$0")/_provision_guard.sh"\n'
        'bash "$sources_dir/write_apt_sources.sh"\n'
        "# Keep the pins in sync with seed_home_skeleton.sh.\n"
        'bash /tmp/install_claude.sh "${CLAUDE_CODE_VERSION}"\n'
        'if [ -f "$setup_dir/install_earlyoom.sh" ]; then\n'
        '    bash "$setup_dir/install_earlyoom.sh"\n'
        "else\n"
        '    bash "$setup_dir/default-workspace-template-install-earlyoom"\n'
        "fi\n"
    )
    for name in (
        "_provision_guard.sh",
        "write_apt_sources.sh",
        "seed_home_skeleton.sh",
        "install_earlyoom.sh",
    ):
        (scripts / name).write_text("")

    assert update_classification.read_provisioner_inputs(tmp_path) == {
        "system/scripts/setup_system.sh",
        ".mngr/apt-snapshot-timestamp",
        # Sourced and run, respectively.
        "system/scripts/_provision_guard.sh",
        "system/scripts/write_apt_sources.sh",
        # Run, inside a branch.
        "system/scripts/install_earlyoom.sh",
        # Not: mentioned only in a comment (seed_home_skeleton.sh), a /tmp
        # download (install_claude.sh), an image-baked name without a sibling.
    }


def test_provisioner_inputs_on_a_tree_without_the_entry_point() -> None:
    # The apply may run against a tree that predates the script (or a test
    # repo without one): the fixed two still count, nothing else does.
    assert update_classification.read_provisioner_inputs(Path("/nonexistent")) == {
        "system/scripts/setup_system.sh",
        ".mngr/apt-snapshot-timestamp",
    }


def test_the_real_provisioner_chains_more_than_its_entry_point() -> None:
    # A parse that silently matched nothing in the real script would key every
    # installer pin bump off the list of two, exactly the gap this exists to
    # close.
    inputs = update_classification.read_provisioner_inputs(_WORKSPACE_ROOT)
    chained = inputs - {
        "system/scripts/setup_system.sh",
        ".mngr/apt-snapshot-timestamp",
    }
    assert chained != set()
    for path in chained:
        assert (_WORKSPACE_ROOT / path).is_file(), path


def test_a_hung_forward_step_rolls_back_naming_the_step(
    apply_repo: Path, capsys
) -> None:
    # The old reveal ran for 1h28m before anyone asked whether it was stuck.
    # A forward step that outlives its budget is a failure with a name, and
    # the rollback carries the per-phase timings that show where it hung.
    runner = _apply_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)
    runner.respond(("npm", "ci"), subprocess.TimeoutExpired(cmd="npm ci", timeout=1200))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    err = capsys.readouterr().err
    assert "npm ci did not finish within 1200s" in err
    assert "apply phase timings:" in err
    assert update_apply_contract.PHASE_SNAPSHOTTED in err


def test_every_apply_reports_its_per_phase_timings(apply_repo: Path, capsys) -> None:
    diff = _FRONTEND_DIFF + _BACKEND_DIFF + _PROVISIONER_DIFF
    runner = _apply_runner(diff, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    err = capsys.readouterr().err
    timing_line = next(
        line for line in err.splitlines() if line.startswith("apply phase timings:")
    )
    for phase in (
        update_apply_contract.PHASE_MERGED,
        update_apply_contract.PHASE_SNAPSHOTTED,
        update_apply_contract.PHASE_REFRESHED,
        update_apply_contract.PHASE_PROVISIONED,
        update_apply_contract.PHASE_BUILT,
        update_apply_contract.PHASE_RESTARTED,
    ):
        assert f"{phase} +" in timing_line


def test_marker_phase_timings_roundtrip_and_tolerate_older_markers(
    tmp_path: Path,
) -> None:
    marker = _plant_marker(tmp_path)
    marker.phase_timings = {
        update_apply_contract.PHASE_MERGED: 1001.0,
        update_apply_contract.PHASE_BUILT: 1007.5,
    }
    update_apply_contract.write_marker(marker, tmp_path, now=lambda: 1010.0)
    read = update_apply_contract.read_marker(tmp_path)
    assert read is not None
    assert read.phase_timings == {
        update_apply_contract.PHASE_MERGED: 1001.0,
        update_apply_contract.PHASE_BUILT: 1007.5,
    }

    # A marker written by an older apply carries no timings at all.
    older = json.loads(update_apply_contract.marker_path(tmp_path).read_text())
    del older["phase_timings"]
    update_apply_contract.marker_path(tmp_path).write_text(json.dumps(older))
    read = update_apply_contract.read_marker(tmp_path)
    assert read is not None
    assert read.phase_timings == {}


def test_a_marker_that_is_not_an_object_is_ignored_not_fatal(
    apply_repo: Path, capsys
) -> None:
    # Well-formed JSON of the wrong shape (a list, a string) must degrade like
    # a torn write does: read_marker promises a corrupt marker never wedges the
    # recovery decision, and the cron re-reads it every five minutes forever.
    update_apply_contract.marker_path(apply_repo).parent.mkdir(parents=True)
    update_apply_contract.marker_path(apply_repo).write_text(
        json.dumps([{"phase": "merged"}])
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    assert update_apply_contract.read_marker(apply_repo) is None
    assert "not a valid marker" in capsys.readouterr().err
    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo, if_stale=True) == 0
    assert runner.calls == []


def test_emergency_when_rollback_cannot_restore_health(
    apply_repo: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "the-lead")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    # The merged backend pre-flights fine; it is the live service that never
    # comes back after the rollback's restart.
    def live_never_healthy(url: str) -> int | None:
        return 500 if _is_live(url) else 200

    code = _apply(runner, _FakeHttp(live_never_healthy), _FakeSpawner(), apply_repo)

    assert code == 3
    # The pre-apply copies are the operator's way back: kept, and named.
    bundle_copy = _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name)
    assert bundle_copy.exists()
    assert str(bundle_copy) in capsys.readouterr().err
    assert not _marker_exists(apply_repo)
    # The marker is gone, so the record is the only thing left that can say who
    # was driving this, what failed, and where the copies are.
    record = _read_emergency(apply_repo)
    assert record["dri_agent"] == "the-lead"
    assert "boom" in record["reason"]
    assert record["snapshots_dir"] == str(bundle_copy.parent)


def _plant_emergency(repo_root: Path) -> None:
    update_apply_contract.write_emergency(
        repo_root, "an earlier apply's rollback failed", "the-lead", lambda: 1.0
    )


@pytest.mark.parametrize(
    ("page_responder", "is_record_kept"),
    [(_built_app_page, False), (_placeholder_page, True)],
    ids=["healthy-ui", "broken-ui"],
)
@pytest.mark.parametrize(
    ("diff", "is_build_failing", "expected_code"),
    [(_BACKEND_DIFF, False, 0), (_FRONTEND_DIFF, True, 2)],
    ids=["applied", "rolled-back"],
)
def test_the_emergency_record_comes_down_only_over_a_confirmed_ui(
    apply_repo: Path,
    diff: str,
    is_build_failing: bool,
    expected_code: int,
    page_responder: Callable[[str], update_runtime.FetchedPage],
    is_record_kept: bool,
) -> None:
    # The banner keys off the record's mere presence, so an outcome that ends
    # with the workspace confirmed healthy has to take it down -- a rollback
    # that puts known-good code back just as much as an apply that lands, which
    # is why the outcome axis here is crossed rather than nested: the rule turns
    # on the UI alone. A clear that quietly stopped happening would leave a
    # workspace saying it may be broken forever, with nothing to contradict it.
    # The broken-UI half is the case that actually happens, since a UI that is
    # already down is the usual aftermath of the failure that wrote the record:
    # neither outcome probes its way back to a working one -- the backend
    # answers, the closing line names the breakage, and the user still cannot
    # see the workspace -- so clearing on that would take the banner away from
    # the one workspace that still needs it.
    _plant_emergency(apply_repo)
    runner = _apply_runner(diff, apply_repo)
    if is_build_failing:
        runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))
    http = _FakeHttp(_all_healthy, page_responder=page_responder)

    code = _apply(runner, http, _FakeSpawner(), apply_repo)

    assert code == expected_code
    assert update_apply_contract.emergency_path(apply_repo).exists() is is_record_kept


def test_an_apply_that_repairs_an_already_broken_ui_clears_the_emergency_record(
    apply_repo: Path, capsys
) -> None:
    # The record's usual aftermath is a UI that is down, which is exactly the
    # baseline that used to keep it from ever being cleared: an apply held to
    # no frontend standard would land, find the UI working, and still leave
    # the banner up until some later apply that happened to start healthy.
    _plant_emergency(apply_repo)
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)

    def page_responder(url: str) -> update_runtime.FetchedPage:
        # Down before the apply, serving once the merged backend is up.
        return _built_app_page(url) if runner.ran(*_RESTART) else _placeholder_page(url)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy, page_responder=page_responder),
        _FakeSpawner(),
        apply_repo,
    )

    assert code == 0
    assert not update_apply_contract.emergency_path(apply_repo).exists()
    assert "confirmed healthy" in capsys.readouterr().err.strip().splitlines()[-1]


def test_a_rollback_that_repairs_an_already_broken_ui_clears_the_emergency_record(
    apply_repo: Path, capsys
) -> None:
    _plant_emergency(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))
    builds = {"seen": 0}

    def count_builds(argv: list[str]) -> None:
        if argv[:3] == ["npm", "run", "build"]:
            builds["seen"] += 1

    runner.on_command = count_builds

    def page_responder(url: str) -> update_runtime.FetchedPage:
        # Down at the baseline; the restored pre-apply bundle serves.
        return _built_app_page(url) if builds["seen"] else _placeholder_page(url)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy, page_responder=page_responder),
        _FakeSpawner(),
        apply_repo,
    )

    assert code == 2
    assert not update_apply_contract.emergency_path(apply_repo).exists()
    assert "confirmed healthy" in capsys.readouterr().err.strip().splitlines()[-1]


def test_a_regressed_frontend_is_rolled_back(apply_repo: Path) -> None:
    # The app-shell probe answers, in order: built (the pre-apply baseline),
    # the placeholder (the apply regressed it), built again (the rollback
    # restored it) -- so the apply must roll back and confirm recovery.
    shell_answers = [_built_app_page, _placeholder_page, _built_app_page]

    def page_responder(url: str) -> update_runtime.FetchedPage:
        if url.endswith(".js"):
            return _built_app_page(url)
        answer = shell_answers.pop(0) if len(shell_answers) > 1 else shell_answers[0]
        return answer(url)

    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.build_stamp = "built-by-this-apply"

    code = _apply(
        runner,
        _FakeHttp(_all_healthy, page_responder=page_responder),
        _FakeSpawner(),
        apply_repo,
    )

    assert code == 2
    assert runner.ran("git", "checkout", _ROLLBACK, "--")
    # Restored from the pre-apply copy, not the regressing build the emulated
    # build left in place.
    assert _bundle_exists(apply_repo)
    assert _installed_stamp(apply_repo) is None


def test_a_build_that_writes_no_bundle_is_a_failure_not_a_success(
    apply_repo: Path,
) -> None:
    # A build tool killed after emptying its output directory can still exit 0.
    # Trusting the exit code alone would report success on an empty bundle and
    # hand the user a blank page.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.is_build_output_written = False

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert _bundle_exists(apply_repo)  # the pre-apply copy is back


def test_a_rollback_whose_own_git_fails_is_an_emergency_that_keeps_the_copies(
    apply_repo: Path, capsys
) -> None:
    # The rollback's git steps run with check=True. An escape there would
    # surface as a traceback over a part-restored tree whose bundle the failed
    # build already destroyed, and would take the emergency record and the
    # copies with it. Not recovering is what exit 3 is for, and the copies are
    # what make it survivable.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="type error"))
    runner.respond(
        ("git", "checkout"),
        subprocess.CalledProcessError(1, ["git", "checkout"], stderr="index.lock"),
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 3

    assert _read_emergency(apply_repo)["reason"]
    kept = _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name)
    assert (kept / "index.html").exists()
    assert str(kept) in capsys.readouterr().err


def test_a_rollback_whose_git_cannot_be_spawned_is_an_emergency_too(
    apply_repo: Path,
) -> None:
    # The same escape hatch for the other way a rollback step fails: an
    # OSError (git itself missing, an exec failure) is not a CalledProcessError,
    # and must reach the same emergency exit rather than a traceback.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))
    runner.respond(("git", "checkout"), FileNotFoundError("git: not found"))

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 3

    assert "boom" in _read_emergency(apply_repo)["reason"]
    assert not _marker_exists(apply_repo)


def test_a_backend_only_emergency_is_not_pointed_at_the_bundle_copy(
    apply_repo: Path, capsys
) -> None:
    # Same exit 3, but nothing here ever wrote the bundle directory: the build
    # is the only step that empties it, and the rollback restores tracked files
    # while it is untracked output. So the copy is byte-identical to what is
    # already being served, and offering it would send someone whose UI is down
    # for a backend reason off to copy a bundle over itself.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy, page_responder=_placeholder_after(runner, *_RESTART))

    assert _apply(runner, http, _FakeSpawner(), apply_repo) == 3

    assert "bundle was kept" not in capsys.readouterr().err


# apply: the already-broken-frontend baseline
#
# The apply is answerable for *regressions*: a workspace that was not serving a
# working frontend before it started does not get its update rolled back for
# still not serving one afterwards -- that would lose the change without fixing
# anything. The baseline is measured once, before any destructive step, and the
# closing report is held to it either way.


def test_a_frontend_already_broken_beforehand_is_reported_not_rolled_back(
    unbuilt_apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, unbuilt_apply_repo)
    http = _FakeHttp(_all_healthy, page_responder=_placeholder_page)

    code = _apply(runner, http, _FakeSpawner(), unbuilt_apply_repo)

    assert code == 0
    assert not runner.ran("git", "checkout", _ROLLBACK, "--")
    # The lead relays the closing line to the user, so it must not sign off on
    # a UI we have just established they cannot see -- which is exactly what
    # the backend's own health check cannot tell us.
    closing_line = capsys.readouterr().err.strip().splitlines()[-1]
    assert "confirmed healthy" not in closing_line
    assert "not serving a working frontend" in closing_line


def test_a_rollback_does_not_claim_health_over_an_already_broken_frontend(
    apply_repo: Path, capsys
) -> None:
    # The same rule on the rollback path, which never probes the frontend a
    # second time: the health it confirms is the backend's, so the closing line
    # has to say what it could not confirm rather than claim the UI is fine.
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="type error"))
    http = _FakeHttp(_all_healthy, page_responder=_placeholder_page)

    code = _apply(runner, http, _FakeSpawner(), apply_repo)

    assert code == 2
    closing_line = capsys.readouterr().err.strip().splitlines()[-1]
    assert "confirmed healthy" not in closing_line
    assert "cannot confirm it" in closing_line


def test_a_blip_on_the_baseline_probe_does_not_disarm_the_regression_check(
    apply_repo: Path,
) -> None:
    # The baseline probe decides whether the apply is answerable for the
    # frontend at all, and it is wrong in only one direction: a single
    # unanswered request would conclude "already broken" and silently downgrade
    # every later rollback into a warning. So a non-answer is retried, and this
    # apply -- which really does break the frontend -- is still rolled back.
    unanswered: list[str] = []

    def before_the_build(url: str) -> update_runtime.FetchedPage | None:
        if not unanswered:
            unanswered.append(url)
            return None
        return _built_app_page(url)

    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    def page_responder(url: str) -> update_runtime.FetchedPage | None:
        if runner.ran("npm", "run", "build"):
            return _placeholder_page(url)
        return before_the_build(url)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy, page_responder=page_responder),
        _FakeSpawner(),
        apply_repo,
    )

    # Rolled back (and escalated, because the fake keeps serving the
    # placeholder afterwards) rather than exiting 0 with a warning.
    assert code == 3
    assert unanswered  # the blip really did happen


# the frontend probe
#
# The probe asks the two questions a browser would -- is this the real app
# shell, and does its module script load as JavaScript -- because the backend's
# own health endpoint answers 200 for both the not-built placeholder and an
# unserved /assets path.


def _html(body: str, **headers: str) -> update_runtime.FetchedPage:
    return update_runtime.FetchedPage(
        status=200, body=body, headers={"content-type": "text/html", **headers}
    )


_SHELL_WITH_SCRIPT = _html(
    f'<!doctype html><script type="module" src="/assets/{_ASSET_NAME}"></script>'
)


@pytest.mark.parametrize(
    ("shell", "asset", "expected", "is_answered"),
    [
        (None, None, "did not answer a request for the app shell", False),
        (
            update_runtime.FetchedPage(status=503, body="", headers={}),
            None,
            "returned HTTP 503",
            True,
        ),
        (
            _html("not built", **{update_probes.FRONTEND_BUILT_HEADER: "false"}),
            None,
            "'frontend not built' placeholder",
            True,
        ),
        (
            _html("<!doctype html><p>no script here</p>"),
            None,
            "loads no bundled script",
            True,
        ),
        (
            _SHELL_WITH_SCRIPT,
            None,
            "did not answer a request for the bundled script",
            False,
        ),
        (
            _SHELL_WITH_SCRIPT,
            update_runtime.FetchedPage(status=404, body="", headers={}),
            "returned HTTP 404",
            True,
        ),
        # The blank-screen mode: the shell is the real app, but its module
        # script comes back as the SPA fallback HTML, which the browser refuses.
        (_SHELL_WITH_SCRIPT, _html("<!doctype html>"), "rather than JavaScript", True),
    ],
    ids=[
        "no-answer",
        "shell-error",
        "placeholder",
        "no-script",
        "asset-no-answer",
        "asset-missing",
        "asset-is-html",
    ],
)
def test_probe_frontend_names_each_way_the_ui_can_be_broken(
    shell: update_runtime.FetchedPage | None,
    asset: update_runtime.FetchedPage | None,
    expected: str,
    is_answered: bool,
) -> None:
    def page_responder(url: str) -> update_runtime.FetchedPage | None:
        return asset if url.endswith(".js") else shell

    probe = update_probes.probe_frontend(
        _FakeHttp(_all_healthy, page_responder=page_responder), _LIVE_BASE
    )

    assert probe.failure is not None and expected in probe.failure
    # Only an unanswered request is worth asking again; every other shape is
    # the service telling us the frontend really is broken.
    assert probe.is_answered is is_answered


def test_a_healthy_built_app_is_no_failure_at_all() -> None:
    probe = update_probes.probe_frontend(
        _FakeHttp(_all_healthy, page_responder=_built_app_page), _LIVE_BASE
    )

    assert probe.failure is None and probe.is_answered


def test_the_frontend_probe_retries_a_non_answer_but_not_a_verdict() -> None:
    # The two halves of one rule. A non-answer says nothing about the frontend,
    # so it is worth asking again; a verdict -- here the placeholder, arriving
    # as a perfectly healthy 200 -- is the service telling us the frontend is
    # broken, and asking again only spends the budget to reach the same answer.
    answers: list[update_runtime.FetchedPage | None] = [
        None,
        None,
        _built_app_page("/"),
    ]
    retried = _FakeHttp(
        _all_healthy,
        page_responder=lambda url: answers.pop(0) if answers else _built_app_page(url),
    )

    assert (
        update_probes.describe_frontend_failure(retried, _LIVE_BASE, _no_sleep) is None
    )
    assert not answers  # it kept asking until it got an answer

    verdict = _FakeHttp(_all_healthy, page_responder=_placeholder_page)

    assert (
        update_probes.describe_frontend_failure(verdict, _LIVE_BASE, _no_sleep)
        is not None
    )
    assert len(verdict.page_urls) == 1


def test_a_service_that_never_answers_spends_the_budget_and_still_names_a_failure() -> (
    None
):
    # Exhausting the retries has to leave a usable answer behind: the caller
    # turns it into the rollback message, and a UI that will not answer is one
    # the user cannot see either.
    silent = _FakeHttp(_all_healthy, page_responder=lambda _url: None)

    failure = update_probes.describe_frontend_failure(silent, _LIVE_BASE, _no_sleep)

    assert failure is not None
    assert len(silent.page_urls) == update_probes._FRONTEND_PROBE_ATTEMPTS


# the view refresh
#
# The refresh runs last, after the apply has already landed and the live
# workspace is confirmed healthy. It is the one step that must never fail the
# apply: a non-zero exit there reads to the lead as "the update did not land".


@pytest.mark.parametrize(
    "failure",
    [
        OSError("Cannot allocate memory"),
        # Capturing the helper's output decodes what the child wrote, and bytes
        # the stdio encoding cannot decode raise UnicodeDecodeError -- a
        # ValueError, which neither OSError nor SubprocessError covers.
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    ],
    ids=["unspawnable", "undecodable-output"],
)
def test_a_refresh_that_cannot_run_does_not_fail_an_apply_that_landed(
    apply_repo: Path, failure: Exception, capsys
) -> None:
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    runner.respond(("uv", "run", "--no-sync"), failure)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert _refreshed_the_view(runner, apply_repo)  # attempted, not skipped
    assert "an open view may still be showing" in capsys.readouterr().err


# tree restoration


def test_restore_tree_removes_adds_and_checks_out_the_rest(tmp_path: Path) -> None:
    # `--no-renames` makes the diff pure adds/modifies/deletes, and the two
    # halves need opposite treatment: a file the update added has no
    # known-good version to check out, so it has to be removed instead.
    runner = _RecordingRunner()

    update_apply._restore_tree(
        [
            ("A", "system/apps/system_interface/imbue/system_interface/new_module.py"),
            ("M", "system/apps/system_interface/imbue/system_interface/server.py"),
            ("D", "system/apps/system_interface/frontend/src/old.ts"),
        ],
        _ROLLBACK,
        tmp_path,
        runner,
    )

    assert runner.argvs_starting("git", "rm") == [
        [
            "git",
            "rm",
            "--force",
            "--ignore-unmatch",
            "system/apps/system_interface/imbue/system_interface/new_module.py",
        ]
    ]
    assert [c[-1] for c in runner.argvs_starting("git", "checkout")] == [
        "system/apps/system_interface/imbue/system_interface/server.py",
        "system/apps/system_interface/frontend/src/old.ts",
    ]


# apply: marker lifecycle


def test_marker_is_written_before_the_merge_lands(apply_repo: Path) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    seen: dict[str, bool] = {}

    def capture(argv: list[str]) -> None:
        if argv[:2] == ["git", "merge"]:
            seen["marker_at_merge"] = _marker_exists(apply_repo)

    runner.on_command = capture

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert seen["marker_at_merge"] is True
    assert not _marker_exists(apply_repo)  # cleared on the way out


def test_marker_records_the_dri_agent_and_phases(
    apply_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A plan that reaches every phase, so the sequence below is the whole
    # ladder rather than the subset a narrower diff happens to walk.
    diff = (
        _FRONTEND_DIFF
        + _FRONTEND_MANIFEST_DIFF
        + _BACKEND_DIFF
        + _BACKEND_MANIFEST_DIFF
        + "M\tsystem/scripts/setup_system.sh\n"
    )
    runner = _apply_runner(diff, apply_repo)
    phases: list[str] = []
    dri: list[str] = []

    def observe_marker() -> None:
        marker = update_apply_contract.read_marker(apply_repo)
        if marker is not None:
            phases.append(marker.phase)
            dri.append(marker.dri_agent)

    def capture(argv: list[str]) -> None:
        observe_marker()

    # Sampled at every command AND every health probe: the restarted phase is
    # only observable at the post-restart probe, because the marker comes down
    # at the last rollback point -- before any further command runs.
    def probing_responder(url: str) -> int:
        observe_marker()
        return 200

    runner.on_command = capture
    # monkeypatch (not a bare os.environ write): in a real agent workspace
    # MNGR_AGENT_NAME is already set, and it must be restored, not deleted.
    monkeypatch.setenv("MNGR_AGENT_NAME", "test-lead-agent")
    code = _apply(runner, _FakeHttp(probing_responder), _FakeSpawner(), apply_repo)

    assert code == 0
    assert "test-lead-agent" in dri
    # Every phase this plan reaches is recorded, and never out of order: an
    # interrupted apply is read back from the last phase the marker names, so a
    # phase that is skipped or stamped early sends recovery to the wrong place.
    ladder = [
        update_apply_contract.PHASE_STARTED,
        update_apply_contract.PHASE_MERGED,
        update_apply_contract.PHASE_SNAPSHOTTED,
        update_apply_contract.PHASE_REFRESHED,
        update_apply_contract.PHASE_PROVISIONED,
        update_apply_contract.PHASE_BUILT,
        update_apply_contract.PHASE_RESTARTED,
    ]
    assert set(phases) == set(ladder)
    ranks = [ladder.index(phase) for phase in phases]
    assert ranks == sorted(ranks)


def test_marker_comes_down_before_the_view_refresh(apply_repo: Path) -> None:
    # The refresh reloads every open view, and the reloaded shell renders the
    # "update was interrupted" banner off the marker's mere presence -- so a
    # successful apply must clear the marker BEFORE asking the views to reload,
    # or every successful update greets the user with a false interruption
    # banner until they reload again by hand.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    seen: dict[str, bool] = {}

    def capture(argv: list[str]) -> None:
        if argv[:3] == ["uv", "run", "--no-sync"] and argv[3].endswith(
            "refresh_workspace_view.py"
        ):
            seen["marker_at_refresh"] = _marker_exists(apply_repo)

    runner.on_command = capture

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert seen["marker_at_refresh"] is False
    # And it comes after the restart, for the same reason it comes after the
    # probes: a reload issued earlier would put every open view back on the
    # build that is about to be replaced.
    restart_at = next(
        index for index, c in enumerate(runner.calls) if tuple(c[:4]) == _RESTART
    )
    refresh_at = next(
        index
        for index, c in enumerate(runner.calls)
        if c[:3] == ["uv", "run", "--no-sync"]
        and c[3].endswith("refresh_workspace_view.py")
    )
    assert restart_at < refresh_at


def test_marker_is_gone_before_the_post_success_bookkeeping(apply_repo: Path) -> None:
    # env-converge is an apt full-upgrade that can run for minutes, and the
    # update is fully applied, probed healthy, and ledger-recorded before it
    # starts. A marker surviving into that window would make a kill there look
    # like an interrupted apply -- and the unattended recover (boot, cron)
    # would roll back an update that already went live.
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    seen: dict[str, bool] = {}

    def capture(argv: list[str]) -> None:
        if argv[:4] == ["uv", "run", "--no-sync", "env-converge"]:
            seen["marker_at_converge"] = _marker_exists(apply_repo)
        if argv[:2] == ["git", "add"]:
            seen["marker_at_ledger"] = _marker_exists(apply_repo)

    runner.on_command = capture

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert seen["marker_at_ledger"] is False
    assert seen["marker_at_converge"] is False


def test_a_live_marker_blocks_a_concurrent_apply(apply_repo: Path) -> None:
    _plant_marker(apply_repo, dri_agent="other-agent")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        is_pid_live=lambda pid: True,
    )

    assert code == 1
    assert runner.calls == []  # refused before touching anything
    assert _marker_exists(apply_repo)  # the running apply's marker is untouched


def test_a_dead_marker_for_the_same_merge_is_resumed(apply_repo: Path) -> None:
    _plant_marker(
        apply_repo, dri_agent="earlier-run", phase=update_apply_contract.PHASE_MERGED
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    # The interrupted run already landed the merge.
    runner.respond(("git", "merge-base", "--is-ancestor"), _Result(returncode=0))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    # Resumed, not re-merged: the recorded rollback point is used for the diff
    # and no second merge runs.
    assert not runner.ran("git", "merge", "--ff-only")
    assert runner.ran("git", "diff", "--no-renames", "--name-status", _ROLLBACK)
    assert not _marker_exists(apply_repo)


def test_resuming_an_apply_killed_mid_merge_aborts_the_half_merge_first(
    apply_repo: Path,
) -> None:
    _plant_marker(
        apply_repo, dri_agent="earlier-run", phase=update_apply_contract.PHASE_STARTED
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    # The interrupted run died inside `git merge`: the merge is staged
    # (MERGE_HEAD present) but never became a commit.
    runner.respond(("git", "rev-parse", "--verify"), _Result(returncode=0))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    # The half-merge is undone before the clean-tree check can refuse over it,
    # and before anything commits -- a commit on top of a staged merge lands it.
    order = [tuple(c[:3]) for c in runner.calls]
    assert ("git", "merge", "--abort") in order
    assert order.index(("git", "merge", "--abort")) < order.index(
        ("git", "status", "--porcelain")
    )
    # Then the resume re-merges from the clean tree.
    assert runner.ran("git", "merge", "--ff-only")
    assert not _marker_exists(apply_repo)


def test_a_dead_marker_for_a_different_merge_refuses_and_points_at_recover(
    apply_repo: Path, capsys
) -> None:
    _plant_marker(apply_repo, dri_agent="earlier-run", merge_ref="mngr/update-other")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 1
    assert "recover" in capsys.readouterr().err
    assert _marker_exists(apply_repo)  # left for recover to consume


# apply: memory bands


def test_only_the_hungry_forward_steps_are_expendable_and_recovery_is_not(
    unbuilt_apply_repo: Path,
) -> None:
    # Frontend manifest + backend manifest + backend source, failing after the
    # restart, so both the forward steps and the recovery rebuild run. No
    # bundle existed to snapshot, so recovery takes the rebuild branch.
    diff = (
        _FRONTEND_MANIFEST_DIFF
        + _FRONTEND_DIFF
        + _BACKEND_MANIFEST_DIFF
        + _BACKEND_DIFF
    )
    runner = _apply_runner(diff, unbuilt_apply_repo)
    restarts = {"seen": 0}

    def responder(url: str) -> int | None:
        if not _is_live(url):
            return 200
        return 200 if restarts["seen"] >= 2 else 500

    def count(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = count
    spawner = _FakeSpawner()

    code = _apply(runner, _FakeHttp(responder), spawner, unbuilt_apply_repo)

    assert code == 2
    wrapped = [c for c in runner.raw_calls if c[:2] == ["sh", "-c"]]
    unwrapped = [c for c in runner.raw_calls if c[:2] != ["sh", "-c"]]
    wrapped_cmds = [_unwrap_expendable(c) for c in wrapped]
    # Forward hungry steps are tagged: npm ci, the uv installs, uv sync, the
    # build -- and the pre-flight boot.
    assert ["npm", "ci"] in wrapped_cmds
    assert ["npm", "run", "build"] in wrapped_cmds
    assert any(c[:3] == ["uv", "tool", "install"] for c in wrapped_cmds)
    assert any(c[:2] == ["uv", "sync"] for c in wrapped_cmds)
    assert spawner.raw_spawns and spawner.raw_spawns[0][:2] == ["sh", "-c"]
    # git and the restarts never are.
    assert all(c[0] != "git" for c in wrapped_cmds if c)
    assert list(_RESTART) in unwrapped
    # And during recovery nothing is tagged: the recovery-phase npm/uv calls
    # (the rebuild after the rollback) run under the orchestrator's protection.
    # Forward ran exactly one npm ci + one build wrapped; any further ones are
    # recovery's and must be unwrapped.
    recovery_npm = [
        c
        for c in unwrapped
        if c[:2] == ["npm", "ci"] or c[:3] == ["npm", "run", "build"]
    ]
    assert recovery_npm, "recovery should have rebuilt without the expendable tag"
    # The refresh itself, not just any uv call: only the reinstalls and the
    # sync are what recovery has to rebuild untagged.
    recovery_installs = [c for c in unwrapped if c[:3] == ["uv", "tool", "install"]]
    recovery_syncs = [c for c in unwrapped if c[:2] == ["uv", "sync"]]
    assert len(recovery_installs) == 1, (
        "recovery should reinstall the mngr tool untagged"
    )
    assert recovery_syncs, "recovery should re-sync the venv untagged"


def test_the_expendable_wrapper_hands_the_command_its_argv_intact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The real wrapper, not the test's stand-in: `exec "$@"` must not re-split
    # or glob what it is handed. It is a shell, so an argument carrying a space
    # or a metacharacter is exactly where this would go wrong -- and it would
    # go wrong silently, as a build that ran against the wrong path.
    bands = update_banding._load_bands(_WORKSPACE_ROOT)
    assert bands is not None, "the in-tree oom_priority package should be importable"
    monkeypatch.setattr(update_banding, "_BANDS", bands)

    wrapped = update_banding.as_expendable(["npm", "run", "build --out dir", "*"])

    assert wrapped[:2] == ["sh", "-c"]
    # argv is passed positionally, never interpolated into the script.
    assert "build --out dir" not in wrapped[2]
    assert wrapped[2].endswith('exec "$@"')
    assert wrapped[3:] == ["sh", "npm", "run", "build --out dir", "*"]
    # And the counterpart wrapper leaves the command exactly as it was.
    assert update_banding.keep_protected(wrapped) == wrapped


def test_a_tree_without_the_bands_package_runs_unbanded_rather_than_failing(
    tmp_path: Path,
) -> None:
    # The apply is staged and run against older trees by design, and one that
    # predates `oom_priority` must degrade to no banding -- with `as_expendable`
    # falling back to a plain passthrough rather than a wrapper naming a band
    # that does not exist.
    assert update_banding._load_bands(tmp_path) is None
    assert update_banding.as_expendable(["npm", "ci"]) == ["npm", "ci"]


def _write_bands_package(repo_root: Path, body: str) -> Path:
    package = repo_root / "system/services/oom_priority/src/oom_priority"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text("")
    package.joinpath("bands.py").write_text(body)
    return package


def test_a_bands_module_predating_the_tag_helper_degrades_instead_of_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The live failure this guards: the module loads from the *pre-merge* tree,
    # so its surface is whatever release the workspace is updating from --
    # every release through minds-v0.4.1 shipped a bands.py with no
    # `oom_tag_shell_prefix`. Reading it unguarded raised an AttributeError at
    # the first expendable-wrapped step, which is past the merge and past the
    # snapshots, where only ApplyFailed is caught: the workspace was left
    # half-applied with a marker and no rollback. Importable-but-older must
    # degrade exactly like absent.
    monkeypatch.delitem(sys.modules, "oom_priority", raising=False)
    monkeypatch.delitem(sys.modules, "oom_priority.bands", raising=False)
    _write_bands_package(
        tmp_path,
        "AGENT_SUBPROCESS = 900\n"
        "SERVICE_BANDS = {'system_interface': 20}\n"
        "def set_oom_score_adj(pid, adj):\n"
        "    return False\n",
    )

    bands = update_banding._load_bands(tmp_path)

    assert bands is None
    monkeypatch.setattr(update_banding, "_BANDS", bands)
    assert update_banding.as_expendable(["npm", "ci"]) == ["npm", "ci"]


def test_a_bands_module_carrying_the_whole_surface_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The other side of the refusal, so it cannot be satisfied by refusing
    # everything: a module carrying the whole required surface is accepted and
    # actually tagged with.
    monkeypatch.delitem(sys.modules, "oom_priority", raising=False)
    monkeypatch.delitem(sys.modules, "oom_priority.bands", raising=False)
    _write_bands_package(
        tmp_path,
        "AGENT_SUBPROCESS = 900\n"
        "SERVICE_BANDS = {'system_interface': 20}\n"
        "def set_oom_score_adj(pid, adj):\n"
        "    return False\n"
        "def oom_tag_shell_prefix(adj):\n"
        "    return f'tag {adj}; '\n",
    )

    bands = update_banding._load_bands(tmp_path)

    assert bands is not None
    monkeypatch.setattr(update_banding, "_BANDS", bands)
    assert update_banding.as_expendable(["npm", "ci"]) == [
        "sh",
        "-c",
        'tag 900; exec "$@"',
        "sh",
        "npm",
        "ci",
    ]


def test_the_apply_bands_itself_to_the_pre_merge_trees_system_interface_band(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The band is read off the *pre-merge* tree's own map rather than named by
    # this script, which is what lets an apply staged onto an older release
    # band itself the same way it does here. The fake tree deliberately puts
    # the system interface somewhere it is not in this tree, so a band this
    # script hardcoded -- its own constant, or the literal 20 -- would fail
    # here rather than silently agreeing with the current map.
    monkeypatch.delitem(sys.modules, "oom_priority", raising=False)
    monkeypatch.delitem(sys.modules, "oom_priority.bands", raising=False)
    monkeypatch.setattr(update_banding, "_BANDS", None)
    _write_bands_package(
        tmp_path,
        "AGENT_SUBPROCESS = 900\n"
        "SERVICE_BANDS = {'terminal': 10, 'system_interface': 33, 'cron': 55}\n"
        "BANDED_AS = []\n"
        "def set_oom_score_adj(pid, adj):\n"
        "    BANDED_AS.append(adj)\n"
        "    return True\n"
        "def oom_tag_shell_prefix(adj):\n"
        "    return f'tag {adj}; '\n",
    )

    update_banding.protect_from_memory_shed(tmp_path)

    bands = update_banding._BANDS
    assert bands is not None
    assert bands.BANDED_AS == [33]


def test_a_bands_module_whose_map_lacks_the_applys_service_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The band is a key read out of the pre-merge tree's map, so it is as
    # absent-able as an attribute of that tree's module. Unguarded it would be a
    # KeyError out of __main__, before main() -- taking `recover --if-stale`,
    # the boot and cron self-healing for a stale apply, with it.
    monkeypatch.delitem(sys.modules, "oom_priority", raising=False)
    monkeypatch.delitem(sys.modules, "oom_priority.bands", raising=False)
    monkeypatch.setattr(update_banding, "_BANDS", None)
    _write_bands_package(
        tmp_path,
        "AGENT_SUBPROCESS = 900\n"
        "SERVICE_BANDS = {'terminal': 10, 'cron': 55}\n"
        "def set_oom_score_adj(pid, adj):\n"
        "    return True\n"
        "def oom_tag_shell_prefix(adj):\n"
        "    return f'tag {adj}; '\n",
    )

    update_banding.protect_from_memory_shed(tmp_path)

    assert update_banding._BANDS is None
    assert update_banding.as_expendable(["npm", "ci"]) == ["npm", "ci"]


def test_every_bands_attribute_the_script_reads_is_declared_required() -> None:
    # The load-time refusal only protects what _REQUIRED_BANDS_ATTRIBUTES names.
    # A `_BANDS.<attr>` added later without being listed is the same
    # cross-version crash again, and it would surface in a half-applied
    # workspace rather than here. (An attribute reached through `getattr` with a
    # default is already guarded and does not match this form.)
    source = (_PACKAGE_DIR / "update_banding.py").read_text()
    read_attributes = set(re.findall(r"(?<![A-Za-z0-9_])_BANDS\.(\w+)", source))
    assert read_attributes, "the attribute-read pattern stopped matching the script"

    undeclared = read_attributes - set(update_banding._REQUIRED_BANDS_ATTRIBUTES)

    assert not undeclared, (
        f"{sorted(undeclared)} are read off the pre-merge tree's bands module but are "
        "not in _REQUIRED_BANDS_ATTRIBUTES, so a tree predating them still loads"
    )


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["apply", "--merge-ref", "x"], "cwd"),
        (["recover", "--if-stale", "--grace-seconds", "0"], "cwd"),
        (["--repo-root", "/w", "apply", "--merge-ref", "x"], "/w"),
        (["apply", "--repo-root", "/w", "--merge-ref", "x"], "/w"),
        (["apply", "--repo-root=/w"], "/w"),
        # Only the two motions that can be interrupted half-way through
        # replacing what the workspace runs band themselves.
        (["resolve-target", "--local-tags"], None),
        (["classify-merge", "--target", "main"], None),
        ([], None),
        # A flag *value* that happens to spell a banded subcommand must not
        # promote a read-only command into a banded one.
        (["bootstrap-skill", "--ref", "apply"], None),
    ],
    ids=[
        "apply",
        "recover",
        "repo-root-before",
        "repo-root-after",
        "repo-root-equals",
        "resolve-target",
        "classify-merge",
        "no-args",
        "apply-as-a-flag-value",
    ],
)
def test_only_apply_and_recover_band_themselves(
    argv: list[str], expected: str | None
) -> None:
    # Getting this wrong runs the apply unbanded, so a memory shed can kill the
    # orchestrator mid-motion -- the half-applied state the marker and the
    # snapshots exist to prevent. It is a crude parse because banding has to
    # happen before argparse does anything.
    target = update_self.shed_protection_target(argv)

    if expected is None:
        assert target is None
    else:
        assert target == (Path.cwd() if expected == "cwd" else Path(expected))


# apply: the mngr tool environment
#
# The refresh rebuilds the mngr tool's uv tool environment.
# ``uv tool install --reinstall`` rebuilds a tool from its base package alone,
# so both halves of this are load-bearing: WHICH installation is rebuilt
# (``resolve_tool_destinations``, from the console script's own shebang) and WHAT it is
# rebuilt with (``_tool_extras``, read back out of uv's receipt). For the mngr
# tool those extras ARE its plugins.


def _with_receipt(tool: str, body: str) -> None:
    """Give ``tool`` a receipt in the directory the refresh will install into.

    With nothing resolvable on PATH that is the build's pinned tool home, which
    ``_isolate_tool_home`` points at this test's ``tmp_path``.
    """
    tool_dir = tool_env.tools_dir(tool_env.tool_home())
    (tool_dir / tool).mkdir(parents=True, exist_ok=True)
    (tool_dir / tool / update_layout.RECEIPT).write_text(body)


def _install_argv(runner: _RecordingRunner, source_dir: str) -> list[str]:
    """The ``uv tool install`` call that re-pins ``source_dir``."""
    return next(
        argv
        for argv in runner.argvs_starting("uv", "tool", "install")
        if source_dir in argv
    )


def test_the_refresh_preserves_a_tools_registered_plugins(apply_repo: Path) -> None:
    # A bare --reinstall rebuilds a tool from its base package alone. For the
    # mngr tool the extras ARE its plugins, so dropping them leaves a CLI that
    # cannot parse its own plugin config -- an update that breaks the workspace
    # in a new way while reporting success. uv records a git plugin in the
    # receipt in its query form; the refresh hands it back in PEP 508 form.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    receipt_git = f"{_MNGR_GIT}?subdirectory=libs%2F{{sub}}&rev={_MNGR_REV}"
    _with_receipt(
        update_layout.MNGR_TOOL_NAME,
        f"""
        [tool]
        requirements = [
            {{ name = "imbue-mngr", git = "{receipt_git.format(sub="mngr")}" }},
            {{ name = "imbue-mngr-claude", git = "{receipt_git.format(sub="mngr_claude")}" }},
            {{ name = "imbue-mngr-wait", git = "{receipt_git.format(sub="mngr_wait")}" }},
        ]
        """,
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert _install_argv(runner, _MNGR_BASE) == [
        "uv",
        "tool",
        "install",
        _MNGR_BASE,
        "--with",
        _mngr_requirement("imbue-mngr-claude", "libs/mngr_claude"),
        "--with",
        _mngr_requirement("imbue-mngr-wait", "libs/mngr_wait"),
        "--reinstall",
    ]


def test_the_refresh_registers_the_merged_trees_new_plugins(apply_repo: Path) -> None:
    # The receipt names only the plugins a tool was installed with last time.
    # A release that ships a new plugin (opencode, say) merges a settings.toml
    # its agent type needs, and a reinstall from the receipt alone leaves an
    # mngr that rejects its own config at the restart -- so the merged tree's
    # manifest is unioned in without repeating what the receipt already has --
    # and, since the release moved the pin, the
    # manifest's commit replaces the receipt's stale one for a plugin both name.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    stale_rev = "f" * 40
    _with_receipt(
        update_layout.MNGR_TOOL_NAME,
        f"""
        [tool]
        requirements = [
            {{ name = "imbue-mngr", git = "{_MNGR_GIT}?subdirectory=libs%2Fmngr&rev={stale_rev}" }},
            {{ name = "imbue-mngr-claude", git = "{_MNGR_GIT}?subdirectory=libs%2Fmngr_claude&rev={stale_rev}" }},
        ]
        """,
    )
    manifest = apply_repo / update_layout.PLUGIN_MANIFEST_PATH
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        """
        [[plugins]]
        package = "imbue-mngr-claude"
        subdirectory = "libs/mngr_claude"
        tools = ["mngr"]

        [[plugins]]
        package = "imbue-mngr-opencode"
        subdirectory = "libs/mngr_opencode"
        tools = ["mngr"]

        [[plugins]]
        package = "imbue-mngr-wait"
        subdirectory = "libs/mngr_wait"
        tools = ["mngr"]
        """
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert _install_argv(runner, _MNGR_BASE) == [
        "uv",
        "tool",
        "install",
        _MNGR_BASE,
        "--with",
        _mngr_requirement("imbue-mngr-claude", "libs/mngr_claude"),
        "--with",
        _mngr_requirement("imbue-mngr-opencode", "libs/mngr_opencode"),
        "--with",
        _mngr_requirement("imbue-mngr-wait", "libs/mngr_wait"),
        "--reinstall",
    ]


def test_a_workspace_that_vendored_mngr_is_refreshed_from_the_pin(
    apply_repo: Path,
) -> None:
    # A workspace built before mngr was pinned was installed editable from the
    # tree at system/vendor/mngr, which the merge onto the pin deletes. Its
    # receipt still names those paths; the refresh takes every plugin from the
    # manifest at the pin and carries none of the deleted paths along.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    gone = apply_repo / "system" / "vendor" / "mngr"
    # The merge deletes the tracked tree, but each project's gitignored __pycache__ keeps
    # its directory on disk: what makes an editable installable is its pyproject.toml.
    for plugin in ("libs/mngr", "libs/mngr_claude", "libs/mngr_wait"):
        (gone / plugin / "imbue" / "__pycache__").mkdir(parents=True)
    _with_receipt(
        update_layout.MNGR_TOOL_NAME,
        f"""
        [tool]
        requirements = [
            {{ name = "imbue-mngr", editable = "{gone / "libs/mngr"}" }},
            {{ name = "imbue-mngr-claude", editable = "{gone / "libs/mngr_claude"}" }},
            {{ name = "imbue-mngr-wait", editable = "{gone / "libs/mngr_wait"}" }},
        ]
        """,
    )
    manifest = apply_repo / update_layout.PLUGIN_MANIFEST_PATH
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        """
        [[plugins]]
        package = "imbue-mngr-claude"
        subdirectory = "libs/mngr_claude"
        tools = ["mngr"]

        [[plugins]]
        package = "imbue-mngr-wait"
        subdirectory = "libs/mngr_wait"
        tools = ["mngr"]
        """
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert _install_argv(runner, _MNGR_BASE) == [
        "uv",
        "tool",
        "install",
        _MNGR_BASE,
        "--with",
        _mngr_requirement("imbue-mngr-claude", "libs/mngr_claude"),
        "--with",
        _mngr_requirement("imbue-mngr-wait", "libs/mngr_wait"),
        "--reinstall",
    ]


def test_the_refresh_repins_the_base_to_the_in_tree_source(
    apply_repo: Path, tmp_path: Path
) -> None:
    # A receipt that has lost its git source must not make us re-resolve the
    # base from the index -- that would silently swap the pinned commit for a
    # published release.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _with_receipt(
        update_layout.MNGR_TOOL_NAME,
        '[tool]\nrequirements = [{ name = "imbue-mngr" }]\n',
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert _install_argv(runner, _MNGR_BASE) == [
        "uv",
        "tool",
        "install",
        _MNGR_BASE,
        "--reinstall",
    ]


def test_the_refresh_targets_the_installation_actually_on_path(
    apply_repo: Path, tmp_path: Path
) -> None:
    # uv's default tool directory follows $HOME, which is not the one
    # build_workspace.sh installed under -- so defaulting rebuilds a shadow
    # copy nothing on PATH runs, and reports the stale tool everyone actually
    # executes as successfully refreshed.
    bin_dir = tmp_path / "root" / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    tools = tmp_path / "root" / ".local" / "share" / "uv" / "tools"
    (bin_dir / update_layout.MNGR_EXECUTABLE).write_text(
        f"#!{tools}/{update_layout.MNGR_TOOL_NAME}/bin/python3\nimport sys\n"
    )
    (tools / update_layout.MNGR_TOOL_NAME).mkdir(parents=True)
    (tools / update_layout.MNGR_TOOL_NAME / update_layout.RECEIPT).write_text(
        "[tool]\nrequirements = []\n"
    )
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    runner.executables[update_layout.MNGR_EXECUTABLE] = str(
        bin_dir / update_layout.MNGR_EXECUTABLE
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    envs = {
        (argv[4] if argv[3] == "-e" else argv[3]): env
        for argv, env in zip(runner.calls, runner.envs)
        if argv[:3] == ["uv", "tool", "install"] and env is not None
    }
    assert envs[_MNGR_BASE]["UV_TOOL_DIR"] == str(tools)
    assert envs[_MNGR_BASE]["UV_TOOL_BIN_DIR"] == str(bin_dir)


def _install_tool(home: Path, tool_name: str, executable: str) -> tuple[Path, Path]:
    """A uv-style install of tool ``tool_name`` under ``home``, behind console
    script ``executable``: ``(shim, tools_root)``."""
    tools = home / ".local" / "share" / "uv" / "tools"
    (tools / tool_name).mkdir(parents=True, exist_ok=True)
    (tools / tool_name / update_layout.RECEIPT).write_text(
        "[tool]\nrequirements = []\n"
    )
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / executable
    shim.write_text(f"#!{tools}/{tool_name}/bin/python3\nimport sys\n")
    return shim, tools


def test_the_apply_removes_a_stale_mngr_install_that_shadows_the_refreshed_one(
    apply_repo: Path, tmp_path: Path
) -> None:
    # Not gated on the merge's manifests: the box is already broken, whatever
    # this release changes.
    refreshed_shim, refreshed_tools = _install_tool(
        tmp_path / "root", update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    stale_shim, stale_tools = _install_tool(
        tmp_path / "home", update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.executables[update_layout.MNGR_EXECUTABLE] = str(refreshed_shim)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        sweep_homes=[tmp_path / "home", tmp_path / "root"],
    )

    assert code == 0

    assert not stale_shim.exists()
    assert not (stale_tools / update_layout.MNGR_TOOL_NAME).exists()
    assert refreshed_shim.exists()
    assert (refreshed_tools / update_layout.MNGR_TOOL_NAME).is_dir()


def test_a_shim_that_is_not_the_stale_installs_own_is_left_alone(
    tmp_path: Path,
) -> None:
    # The console script under $HOME/.local/bin may belong to something else
    # (a venv script, a hand-written wrapper); only the stale tool's own goes.
    refreshed_shim, _ = _install_tool(
        tmp_path / "root", update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    stale_shim, stale_tools = _install_tool(
        tmp_path / "home", update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    stale_shim.write_text('#!/bin/sh\nexec /somewhere/else/mngr "$@"\n')
    runner = _RecordingRunner()
    runner.executables[update_layout.MNGR_EXECUTABLE] = str(refreshed_shim)

    removed = update_environment.remove_shadowing_mngr_installs(
        runner, [tmp_path / "home", tmp_path / "root"]
    )

    assert removed == [stale_tools / update_layout.MNGR_TOOL_NAME]
    assert stale_shim.exists()


def test_the_only_mngr_install_is_never_removed(tmp_path: Path) -> None:
    # The install on PATH is the one being refreshed, even when it lives under $HOME.
    shim, tools = _install_tool(
        tmp_path / "home", update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    runner = _RecordingRunner()
    runner.executables[update_layout.MNGR_EXECUTABLE] = str(shim)

    removed = update_environment.remove_shadowing_mngr_installs(
        runner, [tmp_path / "home", tmp_path / "root"]
    )

    assert removed == []
    assert shim.exists()
    assert (tools / update_layout.MNGR_TOOL_NAME).is_dir()


def _install_app_tool(
    home: Path, repo_root: Path, package: str, tool_name: str, scripts: Sequence[str]
) -> tuple[Path, list[Path]]:
    """The per-app uv tool an older build installed for ``system/apps/<package>``, laid out
    as ``uv tool install -e`` leaves it: a receipt naming the app's directory as the
    editable source, and a bin-directory symlink to each console script."""
    environment = tool_env.tools_dir(home) / tool_name
    (environment / "bin").mkdir(parents=True)
    (environment / update_layout.RECEIPT).write_text(
        f'[tool]\nrequirements = [{{ name = "{tool_name}", editable = '
        f'"{repo_root / update_layout.APPS_DIR / package}" }}]\n'
    )
    links: list[Path] = []
    for script in scripts:
        (environment / "bin" / script).write_text(f"#!{environment}/bin/python\n")
        link = tool_env.bin_dir(home) / script
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(environment / "bin" / script)
        links.append(link)
    return environment, links


def _old_layout(apply_repo: Path, runtime_home: Path) -> tuple[list[Path], Path]:
    """The app tools a workspace built before the venv-only layout carries -- the shell's
    and the browser's under the pinned home, and a stale shell copy under ``$HOME`` --
    beside the mngr tool: ``(every app-tool path, the mngr environment)``."""
    pinned_home = tool_env.tool_home()
    app_paths: list[Path] = []
    for home, package, tool_name, scripts in (
        (pinned_home, "system_interface", "system-interface", ["system-interface"]),
        (
            pinned_home,
            "browser",
            "browser",
            ["browser-service", "agentic-browser-fleet"],
        ),
        (runtime_home, "system_interface", "system-interface", ["system-interface"]),
    ):
        environment, links = _install_app_tool(
            home, apply_repo, package, tool_name, scripts
        )
        app_paths.extend([environment, *links])
    _, mngr_tools = _install_tool(
        pinned_home, update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
    )
    return app_paths, mngr_tools / update_layout.MNGR_TOOL_NAME


def test_a_landed_apply_removes_the_app_tools_an_old_layout_workspace_carries(
    apply_repo: Path, tmp_path: Path
) -> None:
    # A landed apply removes the per-app tools an older build made from every home they
    # were left in, scripts included, and leaves the mngr tool -- before env-converge
    # re-captures its uv tool record, which would otherwise go on listing them for a
    # rebuilt rootfs to reinstall.
    runtime_home = tmp_path / "home"
    app_paths, mngr_environment = _old_layout(apply_repo, runtime_home)
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    present_at_converge: list[bool] = []

    def watch_converge(argv: list[str]) -> None:
        if argv[:4] == ["uv", "run", "--no-sync", "env-converge"]:
            present_at_converge.append(
                any(path.exists() or path.is_symlink() for path in app_paths)
            )

    runner.on_command = watch_converge

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
        sweep_homes=[runtime_home, tool_env.tool_home()],
    )

    assert code == 0
    assert [path for path in app_paths if path.exists() or path.is_symlink()] == []
    assert mngr_environment.is_dir()
    assert present_at_converge == [False]


def test_a_rolled_back_apply_leaves_the_old_layout_running_as_it_was(
    apply_repo: Path, tmp_path: Path
) -> None:
    # The apply runs from the target's update-self inside a workspace still laid out the
    # old way. When the merged tree fails after its restart, the rollback puts back the
    # real venv directory every app ran from (it waited aside while the merged tree ran
    # from a fresh one) and restarts onto it, and the old app tools are still where they
    # were: nothing is removed from a workspace whose update did not land.
    runtime_home = tmp_path / "home"
    app_paths, _ = _old_layout(apply_repo, runtime_home)
    venv_marker = apply_repo / ".venv" / "marker.txt"
    venv_marker.parent.mkdir()
    venv_marker.write_text("pre-apply")
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    restarts = {"seen": 0}

    def sync_and_count(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = sync_and_count

    def healthy_only_after_the_rollback_restart(url: str) -> int | None:
        if not _is_live(url):
            return 200
        return 200 if restarts["seen"] >= 2 else 500

    code = _apply(
        runner,
        _FakeHttp(healthy_only_after_the_rollback_restart),
        _FakeSpawner(),
        apply_repo,
        sweep_homes=[runtime_home, tool_env.tool_home()],
    )

    assert code == 2
    assert restarts["seen"] == 2
    assert not (apply_repo / ".venv").is_symlink()
    assert venv_marker.read_text() == "pre-apply"
    assert all(path.exists() for path in app_paths)


def test_a_live_apply_sweeps_the_callers_home_and_the_image_builds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An agent runs the apply under HOME=/home/user, where a pre-minds-v0.4.3
    # apply left its copy; the image build's /root is where the refreshed one
    # lives. Both are swept, the caller's first, and a caller with no HOME
    # still sweeps the build's.
    monkeypatch.setenv("HOME", "/home/user")
    assert update_environment.default_sweep_homes() == [
        Path("/home/user"),
        Path(tool_env.DEFAULT_TOOL_HOME),
    ]
    monkeypatch.delenv("HOME")
    assert update_environment.default_sweep_homes() == [
        Path(tool_env.DEFAULT_TOOL_HOME)
    ]


def test_a_tool_with_no_installation_anywhere_goes_to_the_pinned_home(
    apply_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With ``mngr`` not an installed uv tool on PATH there is nothing to
    resolve, and uv's own default is the one answer that is always wrong: it
    follows ``$HOME``, which at runtime is ``/home/user`` and on no PATH. The
    build pins a home precisely because it cannot trust the one it runs under;
    the apply aims at the same one."""
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    assert not runner.executables
    pinned = tool_env.tool_home()

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    mngr_install_env = next(
        env
        for argv, env in zip(runner.calls, runner.envs)
        if argv[:4] == ["uv", "tool", "install", _MNGR_BASE]
    )
    assert mngr_install_env is not None
    assert mngr_install_env["UV_TOOL_DIR"] == str(tool_env.tools_dir(pinned))
    assert mngr_install_env["UV_TOOL_BIN_DIR"] == str(tool_env.bin_dir(pinned))
    assert (
        f"could not identify the uv tool behind '{update_layout.MNGR_EXECUTABLE}' (not an "
        f"installed uv tool on PATH); installing '{update_layout.MNGR_TOOL_NAME}' into "
        f"the build's pinned tool home ({tool_env.bin_dir(pinned)})"
    ) in capsys.readouterr().err


@pytest.mark.parametrize("rung", ["own", "pinned"])
def test_the_copy_taken_aside_is_the_environment_the_reinstall_rebuilds(
    rung: str, apply_repo: Path, tmp_path: Path
) -> None:
    """A rollback restores each copy over the directory it was taken from. A copy
    of any environment but the one the reinstall overwrote would put back the
    wrong thing and leave the rebuilt one standing, so the two must agree at
    every rung of the destination resolution."""
    homes = {"own": tmp_path / "own", "pinned": tool_env.tool_home()}
    for name, home in homes.items():
        env_dir = tool_env.tools_dir(home) / update_layout.MNGR_TOOL_NAME
        env_dir.mkdir(parents=True)
        (env_dir / update_layout.RECEIPT).write_text("[tool]\nrequirements = []\n")
        (env_dir / "home.txt").write_text(name)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    if rung == "own":
        mngr_shim, _ = _install_tool(
            homes["own"], update_layout.MNGR_TOOL_NAME, update_layout.MNGR_EXECUTABLE
        )
        runner.executables[update_layout.MNGR_EXECUTABLE] = str(mngr_shim)
    observed: list[tuple[str, str]] = []

    def _on_install(argv: list[str]) -> None:
        if argv[:4] == ["uv", "tool", "install", _MNGR_BASE]:
            copy = update_apply_contract.snapshots_root(
                apply_repo
            ) / update_environment.tool_snapshot_name(update_layout.MNGR_TOOL_NAME)
            env = runner.envs[-1]
            assert env is not None
            observed.append((env["UV_TOOL_DIR"], (copy / "home.txt").read_text()))

    runner.on_command = _on_install

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert observed == [(str(tool_env.tools_dir(homes[rung])), rung)]


def test_the_refresh_survives_a_tool_with_no_receipt(apply_repo: Path) -> None:
    # No readable receipt means the tool is not installed (or predates
    # receipts); the refresh must still run as the plain install it would
    # otherwise be.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert len(runner.argvs_starting("uv", "tool", "install")) == 1


def test_the_refresh_reports_a_receipt_it_cannot_read(apply_repo: Path, capsys) -> None:
    # A garbled receipt is not the fresh-install case: we had a tool and lost
    # the record of what it was installed with, so the reinstall below rebuilds
    # it without its plugins. Degrading silently would hand back exactly the
    # plugin-less CLI this refresh exists to prevent, and report success.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _with_receipt(
        update_layout.MNGR_TOOL_NAME,
        "[tool]\nrequirements = [",
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert _install_argv(runner, _MNGR_BASE) == [
        "uv",
        "tool",
        "install",
        _MNGR_BASE,
        "--reinstall",
    ]
    reported = capsys.readouterr().err
    assert update_layout.MNGR_TOOL_NAME in reported and "drops any plugins" in reported


def test_tool_location_comes_from_the_console_scripts_shebang(tmp_path: Path) -> None:
    bin_dir = tmp_path / "root" / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    tools = tmp_path / "root" / ".local" / "share" / "uv" / "tools"
    script = bin_dir / update_layout.MNGR_EXECUTABLE
    script.write_text(
        f"#!{tools}/{update_layout.MNGR_TOOL_NAME}/bin/python3\n"
        "# -*- coding: utf-8 -*-\nimport sys\n"
    )
    (tools / update_layout.MNGR_TOOL_NAME).mkdir(parents=True)
    (tools / update_layout.MNGR_TOOL_NAME / update_layout.RECEIPT).write_text(
        "[tool]\nrequirements = []\n"
    )

    location = update_environment._tool_location(script, update_layout.MNGR_TOOL_NAME)

    assert location == (tools, bin_dir)


@pytest.mark.parametrize(
    "contents",
    [
        "import sys\n",  # no shebang at all
        "#!\n",  # a shebang naming no interpreter
        "#!/python3\n",  # too shallow to name a tool directory
    ],
    ids=["no-shebang", "empty-shebang", "shallow-interpreter"],
)
def test_tool_location_declines_what_it_cannot_read(
    contents: str, tmp_path: Path
) -> None:
    # Anything we cannot interpret means we do not know which installation this
    # is, and the caller falls back to letting uv decide -- guessing a directory
    # would be worse than uv's own default.
    script = tmp_path / update_layout.MNGR_EXECUTABLE
    script.write_text(contents)

    assert (
        update_environment._tool_location(script, update_layout.MNGR_TOOL_NAME) is None
    )


def test_tool_location_declines_the_workspace_venvs_console_script(
    tmp_path: Path,
) -> None:
    # mngr is also a `uv sync` member, so PATH can resolve to the venv's own
    # entrypoint. Deriving a "tool directory" from that would build a tool
    # environment inside the served checkout -- dirtying the tree the next
    # apply refuses to run on. No receipt, no deal.
    venv_bin = tmp_path / "workspace" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    script = venv_bin / update_layout.MNGR_EXECUTABLE
    script.write_text(f"#!{venv_bin}/python3\nimport sys\n")

    assert (
        update_environment._tool_location(script, update_layout.MNGR_TOOL_NAME) is None
    )


def test_tool_location_declines_a_script_it_cannot_open(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"

    assert (
        update_environment._tool_location(missing, update_layout.MNGR_TOOL_NAME) is None
    )


# snapshots (real directories)


def test_snapshots_roundtrip_bundles_and_node_modules_but_never_copy_the_venv(
    tmp_path: Path,
) -> None:
    repo_root = _make_apply_repo(tmp_path)
    _write_bundle(repo_root)
    (repo_root / update_layout.NPM_ROOT_DIR / "node_modules").mkdir(
        parents=True, exist_ok=True
    )
    (
        repo_root / update_layout.NPM_ROOT_DIR / "node_modules" / "left-pad.js"
    ).write_text("old")
    (repo_root / ".venv").mkdir()
    (repo_root / ".venv" / "marker.txt").write_text("old-venv")
    plan = _plan(
        [
            "system/apps/system_interface/frontend/src/App.ts",
            "system/apps/system_interface/frontend/package.json",
            "system/apps/system_interface/pyproject.toml",
        ]
    )
    # An app pyproject re-syncs only the venv, so nothing copies the mngr tool aside.
    runner = _RecordingRunner()

    snapshots = update_environment.take_snapshots(
        plan,
        repo_root,
        update_environment.resolve_tool_destinations(plan, runner),
        [],
    )

    assert {record.name for record in snapshots} == {
        *(bundle.snapshot_name for bundle in _LAYOUT.bundles),
        "node_modules",
    }
    # Destroy the originals, as the failed forward steps would.
    for bundle in _LAYOUT.bundles:
        shutil.rmtree(repo_root / bundle.static_dir)
    (repo_root / ".venv" / "marker.txt").write_text("wrecked")
    shutil.rmtree(repo_root / update_layout.NPM_ROOT_DIR / "node_modules")

    failed = update_environment.restore_snapshots(snapshots)

    assert failed == []
    assert _bundle_exists(repo_root)
    # The venv is the swap's to put back, not a copy's.
    assert (repo_root / ".venv" / "marker.txt").read_text() == "wrecked"
    assert (
        repo_root / update_layout.NPM_ROOT_DIR / "node_modules" / "left-pad.js"
    ).read_text() == "old"


def test_existing_snapshot_copies_are_reused_not_overwritten(tmp_path: Path) -> None:
    # A resumed apply must not re-copy: by then the live state may already be
    # part-destroyed, and re-copying would overwrite the good copy with wreckage.
    repo_root = _make_apply_repo(tmp_path)
    _write_bundle(repo_root)
    plan = _plan(["system/apps/system_interface/frontend/src/App.ts"])
    destinations = update_environment.resolve_tool_destinations(
        plan, _RecordingRunner()
    )
    first = update_environment.take_snapshots(plan, repo_root, destinations, [])
    (repo_root / _SHELL_PAGE).write_text("wrecked mid-apply")

    second = update_environment.take_snapshots(plan, repo_root, destinations, first)

    assert [record.copy for record in second] == [record.copy for record in first]
    copy_index = Path(first[0].copy) / "index.html"
    assert "wrecked" not in copy_index.read_text()


def test_a_copy_an_older_apply_named_its_own_way_is_reused_not_retaken(
    tmp_path: Path,
) -> None:
    """A marker an older apply wrote names the shell's copy ``bundle``. A resume that took the
    shell's part-destroyed bundle again under its own name would restore that over the good
    copy."""
    repo_root = _make_apply_repo(tmp_path)
    _write_bundle(repo_root)
    plan = _plan(["system/apps/system_interface/frontend/src/App.ts"])
    destinations = update_environment.resolve_tool_destinations(
        plan, _RecordingRunner()
    )
    older = _named_as_an_older_apply(
        update_environment.take_snapshots(plan, repo_root, destinations, [])
    )
    (repo_root / _SHELL_PAGE).write_text("wrecked mid-apply")

    resumed = update_environment.take_snapshots(plan, repo_root, destinations, older)

    assert resumed == older


def test_a_missing_snapshot_target_degrades_to_a_note(tmp_path: Path, capsys) -> None:
    repo_root = _make_apply_repo(tmp_path)  # no bundle was ever built
    plan = _plan(["system/apps/system_interface/frontend/src/App.ts"])

    snapshots = update_environment.take_snapshots(
        plan,
        repo_root,
        update_environment.resolve_tool_destinations(plan, _RecordingRunner()),
        [],
    )

    assert snapshots == []
    assert "nothing to copy aside" in capsys.readouterr().err


def test_a_copy_that_cannot_be_taken_degrades_to_a_warning(
    tmp_path: Path, capsys
) -> None:
    # Copying aside is a precaution, not a precondition: a workspace where it
    # cannot be done still gets its update, and a failed rollback falls back to
    # rebuilding. Refusing here instead would make the precaution the thing
    # that blocks the repair.
    repo_root = _make_apply_repo(tmp_path)
    _write_bundle(repo_root)
    # The copies' destination cannot be created: its parent is a regular file.
    (repo_root / update_apply_contract.STATE_DIR_REL).mkdir(parents=True)
    (
        repo_root
        / update_apply_contract.STATE_DIR_REL
        / update_apply_contract.SNAPSHOTS_DIRNAME
    ).write_text("not a directory")
    plan = _plan(["system/apps/system_interface/frontend/src/App.ts"])

    snapshots = update_environment.take_snapshots(
        plan,
        repo_root,
        update_environment.resolve_tool_destinations(plan, _RecordingRunner()),
        [],
    )

    assert snapshots == []
    assert (
        f"could not copy '{_SHELL_BUNDLE.snapshot_name}' aside"
        in capsys.readouterr().err
    )
    assert _bundle_exists(repo_root)  # the original is untouched


def test_the_recovery_rebuild_does_not_run_npm_ci_over_a_restored_node_modules(
    unbuilt_apply_repo: Path,
) -> None:
    # `npm ci` deletes node_modules before it installs, so running it during
    # recovery over the copy just put back would destroy the one thing the
    # rollback restored -- and then need a registry to get it back. This
    # workspace has never built a bundle, so recovery takes the rebuild branch
    # (there is no bundle copy to restore) with node_modules already back.
    npm_root = unbuilt_apply_repo / update_layout.NPM_ROOT_DIR
    node_modules = npm_root / "node_modules"
    _write_npm_lockfile(npm_root, _LEFT_PAD)
    _finish_npm_install(node_modules, _LEFT_PAD)
    (node_modules / "left-pad.js").write_text("restored")
    runner = _apply_runner(_FRONTEND_MANIFEST_DIFF + _FRONTEND_DIFF, unbuilt_apply_repo)
    # Only the forward build fails; recovery's rebuild of the known-good tree
    # succeeds, as it must for the rollback to be confirmed.
    runner.respond(
        ("npm", "run", "build"), [_Result(returncode=1, stderr="boom"), _Result()]
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), unbuilt_apply_repo)

    assert code == 2
    assert len(runner.argvs_starting("npm", "run", "build")) == 2  # forward, recovery
    # The forward pass ran the only `npm ci`; recovery rebuilt against the
    # restored node_modules rather than wiping it.
    assert len(runner.argvs_starting("npm", "ci")) == 1
    assert (node_modules / "left-pad.js").read_text() == "restored"


def _remove_node_modules(node_modules: Path) -> None:
    shutil.rmtree(node_modules)


def _empty_node_modules(node_modules: Path) -> None:
    """What a dead `npm ci` leaves: it empties node_modules but keeps the directory."""
    shutil.rmtree(node_modules)
    node_modules.mkdir()


@pytest.mark.parametrize(
    "leave_install",
    [
        pytest.param(_remove_node_modules, id="no-node-modules"),
        pytest.param(_empty_node_modules, id="emptied-by-a-dead-npm-ci"),
        pytest.param(_install_from_an_older_lockfile, id="from-an-older-lockfile"),
    ],
)
def test_a_rollback_rebuild_into_a_tree_with_no_usable_node_modules_installs_first(
    unbuilt_apply_repo: Path,
    tmp_path: Path,
    leave_install: Callable[[Path], None],
) -> None:
    # The forward pass installed the worker's bundles, so it never ran `npm ci`, and no
    # manifest changed -- yet the tree has no usable node_modules. With no bundle copy
    # to put back, recovery has to build, and a build with no dependencies, or without
    # one the lockfile added, dies: an emergency instead of the clean rollback it
    # should be.
    node_modules = unbuilt_apply_repo / update_layout.NPM_ROOT_DIR / "node_modules"
    leave_install(node_modules)
    worker_tree = _make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH)
    runner = _verifiable_runner(_FRONTEND_DIFF, unbuilt_apply_repo)
    runner.respond(
        ("npm", "run", "build"), _Result(returncode=127, stderr="sh: 1: tsc: not found")
    )
    restarts = {"seen": 0}

    def shell_unhealthy_until_recovery(url: str) -> int | None:
        if _is_live(url) and restarts["seen"] < 2:
            return 500
        return 200

    def install_or_count_restarts(argv: list[str]) -> None:
        if argv[:2] == ["npm", "ci"]:
            _finish_npm_install(node_modules)
            runner.respond(("npm", "run", "build"), _Result())
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = install_or_count_restarts

    code = _apply(
        runner,
        _FakeHttp(shell_unhealthy_until_recovery),
        _FakeSpawner(),
        unbuilt_apply_repo,
        worker_tree=worker_tree,
    )

    assert code == 2
    assert runner.argvs_starting("npm") == [["npm", "ci"], ["npm", "run", "build"]]
    npm_root = str(unbuilt_apply_repo / update_layout.NPM_ROOT_DIR)
    assert runner.cwds_of("npm") == [npm_root, npm_root]


def _serve_only_the_shell_bundle(repo_root: Path) -> None:
    """What a tree without the npm workspace served before the apply: the shell's bundle alone."""
    for bundle in _LAYOUT.bundles:
        if bundle != _SHELL_BUNDLE:
            shutil.rmtree(repo_root / bundle.static_dir, ignore_errors=True)


def _restore_into_a_pre_split_tree(runner: _RecordingRunner, repo_root: Path) -> None:
    """Make the rollback's tree restore land on a tree without the npm workspace: no
    ``system/package.json`` and no other app's frontend, just the shell's. The merged tree
    the apply reads before then has the workspace, as every release since it does. What git
    does not track under a removed frontend (its ``node_modules``) stays, as git leaves it."""
    observe = runner.on_command
    is_restored = False

    def restore(argv: list[str]) -> None:
        nonlocal is_restored
        if observe is not None:
            observe(argv)
        if is_restored or argv[:2] not in (["git", "rm"], ["git", "checkout"]):
            return
        is_restored = True
        (repo_root / update_layout.NPM_ROOT_DIR / "package.json").unlink()
        for bundle in _LAYOUT.bundles:
            if bundle == _SHELL_BUNDLE:
                continue
            frontend = repo_root / bundle.frontend_dir
            for entry in frontend.iterdir():
                if entry.name == "node_modules":
                    continue
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
            if not any(frontend.iterdir()):
                frontend.rmdir()

    runner.on_command = restore


def test_a_rollback_into_a_pre_split_tree_restores_the_shell_bundle_without_a_rebuild(
    apply_repo: Path,
) -> None:
    # A rollback can land on a tree with no npm workspace and no chat bundle. The
    # shell's bundle was copied aside,
    # and that is every bundle the restored tree serves -- so recovery puts it back
    # and rebuilds nothing, rather than running npm at a root the tree does not have.
    _serve_only_the_shell_bundle(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    _restore_into_a_pre_split_tree(runner, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert (
        len(runner.argvs_starting("npm", "run", "build")) == 1
    )  # the forward build only
    assert (apply_repo / _SHELL_PAGE).exists()
    assert not (apply_repo / _CHAT_BUNDLE.static_dir).exists()


def test_a_rollback_into_a_pre_split_tree_ignores_the_chat_frontend_directory_git_left_behind(
    apply_repo: Path,
) -> None:
    # The forward build leaves ignored vite temp files under the chat frontend's
    # node_modules, and `git rm` cannot take a directory that still holds them, so the
    # rollback leaves `system/apps/chat/frontend/` standing with nothing tracked in it.
    # That is no chat frontend: recovery must not count a chat bundle the restored tree
    # cannot build, which would rebuild where restoring the shell's copy was the whole
    # job and then fail on the chat bundle that never comes.
    _serve_only_the_shell_bundle(apply_repo)
    (apply_repo / _CHAT_BUNDLE.frontend_dir / "node_modules" / ".vite-temp").mkdir(
        parents=True
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    _restore_into_a_pre_split_tree(runner, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert (
        len(runner.argvs_starting("npm", "run", "build")) == 1
    )  # the forward build only
    assert (apply_repo / _SHELL_PAGE).exists()
    assert not (apply_repo / _CHAT_BUNDLE.static_dir).exists()


def test_a_rollback_into_a_pre_split_tree_removes_the_chat_bundle_the_forward_build_wrote(
    apply_repo: Path,
) -> None:
    # The forward build succeeds and writes the chat bundle; the apply then fails on the
    # chat probe. Nothing copied that bundle aside (it did not exist before), the tree
    # restore only touches tracked paths, and a tree without the chat frontend neither
    # tracks nor ignores it -- so recovery must remove it, or the rolled-back tree is dirty and
    # the retry the rollback promises is refused.
    _serve_only_the_shell_bundle(apply_repo)
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    restarts = {"seen": 0}

    def chat_unhealthy_until_recovery(url: str) -> update_runtime.FetchedPage:
        if url == _health_url(_CHAT_ROW_URL) and restarts["seen"] < 2:
            return update_runtime.FetchedPage(status=503, body="", headers={})
        return _built_app_page(url)

    def count_restarts(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = count_restarts
    _restore_into_a_pre_split_tree(runner, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy, chat_unhealthy_until_recovery),
        _FakeSpawner(),
        apply_repo,
    )

    assert code == 2
    assert (apply_repo / _SHELL_PAGE).exists()
    assert not (apply_repo / _CHAT_BUNDLE.static_dir).exists()


def test_a_rollback_into_a_tree_from_before_an_apps_frontend_does_not_rebuild_its_bundle(
    apply_repo: Path,
) -> None:
    # testtest, 2026-09-27: the restored tree has the npm workspace but predates the
    # getting_started app, so its bundle was never built and had no copy to put back.
    # Counting it as one of the restored tree's bundles sent recovery into a rebuild
    # that cannot write it, and the rollback ended in an emergency over a bundle that
    # tree never had -- where restoring the shell's and chat's copies was the whole job.
    getting_started = next(
        bundle for bundle in _LAYOUT.bundles if bundle.app == "getting_started"
    )
    shutil.rmtree(apply_repo / getting_started.static_dir)
    runner = _apply_runner(
        _FRONTEND_DIFF + f"A\t{getting_started.frontend_dir}/package.json\n", apply_repo
    )
    runner.respond(
        ("npm", "run", "build"), [_Result(returncode=1, stderr="boom"), _Result()]
    )

    def remove_on_restore(argv: list[str]) -> None:
        if argv[:2] == ["git", "rm"] and argv[-1].startswith(
            getting_started.frontend_dir
        ):
            shutil.rmtree(apply_repo / getting_started.frontend_dir)
            runner.unwritten_bundle_apps = frozenset({getting_started.app})

    runner.on_command = remove_on_restore

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2
    assert (
        len(runner.argvs_starting("npm", "run", "build")) == 1
    )  # the forward build only
    assert (apply_repo / _SHELL_PAGE).exists()
    assert (apply_repo / _CHAT_PAGE).exists()
    assert not (apply_repo / getting_started.static_dir).exists()


@pytest.mark.parametrize(
    "is_script_in_restored_tree",
    [
        pytest.param(False, id="tree-from-before-the-fetch"),
        pytest.param(True, id="tree-that-fetches-them-too"),
    ],
)
def test_a_rollback_removes_the_mngr_assets_only_from_a_tree_that_does_not_fetch_them(
    apply_repo: Path, is_script_in_restored_tree: bool
) -> None:
    # The forward refresh fetches the mngr assets into a directory the merged tree
    # ignores. A restored tree from before the fetch script neither tracks nor ignores
    # it, so left standing it is an untracked file that refuses every later apply. A
    # restored tree that fetches them too keeps them: they are its own ignored output.
    (apply_repo / ".venv").mkdir()
    script = apply_repo / update_layout.MNGR_ASSETS_SCRIPT
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("")
    assets = apply_repo / update_layout.MNGR_ASSETS_DIR
    script_status = "M" if is_script_in_restored_tree else "A"
    runner = _apply_runner(
        _BACKEND_MANIFEST_DIFF
        + f"{script_status}\t{update_layout.MNGR_ASSETS_SCRIPT}\n",
        apply_repo,
    )

    def fetch_and_restore(argv: list[str]) -> None:
        if argv == ["bash", str(script)]:
            (assets / "apps").mkdir(parents=True, exist_ok=True)
            (assets / ".commit").write_text(f"{_MNGR_REV} 0123456789ab\n")
        if argv[:2] == ["git", "rm"] and argv[-1] == update_layout.MNGR_ASSETS_SCRIPT:
            script.unlink()

    runner.on_command = fetch_and_restore
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    assert runner.ran("bash", str(script))
    assert assets.exists() == is_script_in_restored_tree


def test_a_rollback_into_a_pre_split_tree_rebuilds_at_the_shell_frontend(
    unbuilt_apply_repo: Path,
) -> None:
    # Nothing was copied aside (the tree never built a bundle), so recovery rebuilds --
    # from the shell's own frontend directory, where a tree without the npm workspace
    # keeps its manifest and node_modules, not from the merged tree's npm root.
    runner = _apply_runner(_FRONTEND_MANIFEST_DIFF + _FRONTEND_DIFF, unbuilt_apply_repo)
    _restore_into_a_pre_split_tree(runner, unbuilt_apply_repo)
    runner.respond(
        ("npm", "run", "build"), [_Result(returncode=1, stderr="boom"), _Result()]
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), unbuilt_apply_repo)

    assert code == 2
    npm_root = str(unbuilt_apply_repo / update_layout.NPM_ROOT_DIR)
    shell_frontend = str(unbuilt_apply_repo / _SHELL_BUNDLE.frontend_dir)
    # The forward pass ran at the merged tree's npm root; recovery at the restored tree's.
    assert runner.cwds_of("npm", "ci") == [npm_root, shell_frontend]
    assert runner.cwds_of("npm", "run", "build") == [npm_root, shell_frontend]


def test_a_rollback_into_a_pre_split_tree_reinstalls_the_shell_frontends_node_modules(
    unbuilt_apply_repo: Path,
) -> None:
    # The forward `npm ci` at the workspace root empties every member's node_modules, the
    # shell frontend's included, and the forward build then leaves only vite's temp files
    # there -- so the directory standing is no sign of an install. Nothing copied it aside
    # (only the workspace root's is), so recovery's rebuild at the shell frontend must
    # reinstall from the restored lockfile first.
    shell_frontend = unbuilt_apply_repo / _SHELL_BUNDLE.frontend_dir
    (shell_frontend / "node_modules" / ".vite-temp").mkdir(parents=True)
    runner = _apply_runner(_FRONTEND_MANIFEST_DIFF + _FRONTEND_DIFF, unbuilt_apply_repo)
    _restore_into_a_pre_split_tree(runner, unbuilt_apply_repo)
    runner.respond(
        ("npm", "run", "build"), [_Result(returncode=1, stderr="boom"), _Result()]
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), unbuilt_apply_repo)

    assert code == 2
    npm_root = str(unbuilt_apply_repo / update_layout.NPM_ROOT_DIR)
    assert runner.cwds_of("npm", "ci") == [npm_root, str(shell_frontend)]
    assert runner.cwds_of("npm", "run", "build") == [npm_root, str(shell_frontend)]


def test_a_rollback_rebuilds_the_mngr_tool_it_could_not_copy_aside(
    apply_repo: Path, capsys
) -> None:
    # The venv copy alone is not the environment: the mngr tool is recorded
    # (and restored) separately, and one that could not be located at snapshot
    # time has no copy to put back. A rollback that keyed the rebuild on the
    # venv alone reported success with the tool still built from the
    # rolled-back-away tree -- the ModuleNotFoundError-on-mngr state.
    (apply_repo / ".venv").mkdir()
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)  # no tools on PATH
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    # The forward installs are wrapped expendable; recovery's are not, and
    # they must have happened even though the venv copy went back fine.
    recovery_installs = [
        c for c in runner.raw_calls if c[:3] == ["uv", "tool", "install"]
    ]
    assert len(recovery_installs) == 1
    assert "nothing to copy aside for 'tool-imbue-mngr'" in capsys.readouterr().err


@pytest.mark.parametrize("has_previous_venv", [True, False])
def test_an_app_only_rollback_resyncs_the_venv_only_when_it_has_none_to_switch_back_to(
    apply_repo: Path, has_previous_venv: bool
) -> None:
    # The forward sync filled a fresh venv from the merged app pyproject. Switching the
    # link back to the previous one undoes that on its own; with none, only a sync from
    # the restored tree does. The mngr tool was never touched, so nothing reinstalls it.
    previous = _link_live_venv(apply_repo) if has_previous_venv else None
    runner = _apply_runner(_APP_PYPROJECT_DIFF, apply_repo)
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    # The forward sync is wrapped expendable; recovery's is not.
    recovery_syncs = [c for c in runner.raw_calls if c[:2] == ["uv", "sync"]]
    assert len(recovery_syncs) == (0 if has_previous_venv else 1)
    if previous is not None:
        assert _venv_target(apply_repo) == previous.resolve()
        assert (previous / "bin" / "marker.txt").read_text() == "pre-apply venv"
    assert not runner.ran("uv", "tool", "install")


def test_a_backend_manifest_rollback_resyncs_the_venv_it_cannot_switch_back(
    apply_repo: Path,
) -> None:
    # The mngr tool's copy comes back, so nothing reinstalls it, but there is no venv to
    # switch back to: only a sync from the restored tree undoes the forward one.
    pinned_env = tool_env.tools_dir(tool_env.tool_home()) / update_layout.MNGR_TOOL_NAME
    pinned_env.mkdir(parents=True)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    # The forward calls are wrapped expendable; recovery's are not.
    assert [c for c in runner.raw_calls if c[:2] == ["uv", "sync"]] == [
        ["uv", "sync", "--all-packages", "--frozen"]
    ]
    assert not [c for c in runner.raw_calls if c[:3] == ["uv", "tool", "install"]]


def test_a_rollback_restores_the_tool_env_the_last_resort_reinstalled(
    apply_repo: Path,
) -> None:
    # With nothing resolvable on PATH the refresh installs into the build's
    # pinned tool home, and `uv tool install --reinstall` rebuilds what stands
    # there from scratch. So the snapshot has to name that same directory: asked
    # from PATH alone it copied nothing aside, and the rollback was left
    # re-resolving the mngr tool over the network -- on a box that often has
    # none, in the one case where it has just lost its mngr.
    (apply_repo / ".venv").mkdir()
    pinned_env = tool_env.tools_dir(tool_env.tool_home()) / update_layout.MNGR_TOOL_NAME
    pinned_env.mkdir(parents=True)
    (pinned_env / "marker.txt").write_text("pre-apply")
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)  # no tools on PATH
    mngr_install = ["uv", "tool", "install", _MNGR_BASE]

    def rebuild_from_scratch(argv: list[str]) -> None:
        if argv[: len(mngr_install)] == mngr_install:
            shutil.rmtree(pinned_env)
            pinned_env.mkdir(parents=True)

    runner.on_command = rebuild_from_scratch
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    assert (pinned_env / "marker.txt").read_text() == "pre-apply"
    # Put back by copy, so recovery needed no reinstall of its own: the untagged
    # calls (recovery's) hold no mngr install.
    assert [c for c in runner.raw_calls if c[: len(mngr_install)] == mngr_install] == []


@dataclass
class _FakeUvToolInstall:
    """What ``uv tool install <mngr> --reinstall`` does to the disk, as uv's
    ``finalize_tool_install`` does it: unlink the entrypoints the existing receipt
    lists, rebuild the environment, then refuse -- removing the new environment -- when
    any entrypoint's path already exists (following the link, so one that dangled into
    the old environment exists again once the new one has its script); otherwise link
    each of ``merged_scripts`` (what the merged pin declares) into the bin directory and
    write the receipt.

    Installed as the runner's ``on_command``; ``is_failing_next`` makes the next install
    die after the old one is gone, as a failed resolve does.
    """

    runner: _RecordingRunner
    home: Path
    merged_scripts: tuple[str, ...]
    tool_name: str = update_layout.MNGR_TOOL_NAME
    is_failing_next: bool = False

    @property
    def environment(self) -> Path:
        return tool_env.tools_dir(self.home) / self.tool_name

    @property
    def bin_dir(self) -> Path:
        return tool_env.bin_dir(self.home)

    def install(self, scripts: Sequence[str]) -> None:
        """Lay the tool down with ``scripts`` as its entrypoints, as a clean install does."""
        shutil.rmtree(self.environment, ignore_errors=True)
        (self.environment / "bin").mkdir(parents=True)
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        for script in scripts:
            (self.environment / "bin" / script).write_text(
                f"#!{self.environment}/bin/python3\nimport sys\n"
            )
            (self.bin_dir / script).symlink_to(self.environment / "bin" / script)
        entrypoints = "".join(
            f'    {{ name = "{script}", install-path = "{self.bin_dir / script}", '
            f'from = "{self.tool_name}" }},\n'
            for script in scripts
        )
        (self.environment / update_layout.RECEIPT).write_text(
            f"[tool]\nrequirements = []\nentrypoints = [\n{entrypoints}]\n"
        )

    def __call__(self, argv: list[str]) -> None:
        if argv[:3] != ["uv", "tool", "install"]:
            return
        self.runner.respond(("uv", "tool", "install"), _Result())
        if argv[3:4] != [_MNGR_BASE]:
            return
        receipt = self.environment / update_layout.RECEIPT
        if receipt.is_file():
            for entrypoint in tomllib.loads(receipt.read_text())["tool"]["entrypoints"]:
                Path(entrypoint["install-path"]).unlink(missing_ok=True)
        shutil.rmtree(self.environment, ignore_errors=True)
        scripts = sorted(self.merged_scripts)
        if self.is_failing_next:
            self.is_failing_next = False
            self._refuse("error: Failed to resolve")
            return
        (self.environment / "bin").mkdir(parents=True)
        for script in scripts:
            (self.environment / "bin" / script).write_text("")
        existing = [script for script in scripts if (self.bin_dir / script).exists()]
        if existing:
            self._refuse(f"error: Executable already exists: {', '.join(existing)}")
            return
        self.install(scripts)

    def _refuse(self, stderr: str) -> None:
        shutil.rmtree(self.environment, ignore_errors=True)
        self.runner.respond(
            ("uv", "tool", "install"), _Result(returncode=2, stderr=stderr)
        )

    def entrypoints_into_environment(self) -> dict[str, bool]:
        """Every bin-directory link into the tool's environment, by name: whether it
        reaches a script."""
        return {
            link.name: link.exists()
            for link in sorted(self.bin_dir.iterdir())
            if link.is_symlink()
            and Path(os.readlink(link)).parent.parent == self.environment
        }


_ADDED_SCRIPT = "mngr-added"


def _mngr_tool_with_scripts(
    apply_repo: Path, tmp_path: Path, runner: _RecordingRunner
) -> _FakeUvToolInstall:
    """The mngr tool installed with its one entrypoint, under a merged pin that declares a
    second one. The workspace venv is there to copy aside, so a rollback restores both
    environments by copy and reinstalls nothing."""
    (apply_repo / ".venv").mkdir()
    uv = _FakeUvToolInstall(
        runner, tmp_path / "root", (update_layout.MNGR_EXECUTABLE, _ADDED_SCRIPT)
    )
    uv.install([update_layout.MNGR_EXECUTABLE])
    runner.executables[update_layout.MNGR_EXECUTABLE] = str(
        uv.bin_dir / update_layout.MNGR_EXECUTABLE
    )
    runner.on_command = uv
    return uv


@pytest.mark.parametrize(
    "is_install_failing",
    [
        # The 2026-09-26 apply: the reinstall linked the new entrypoint, the apply failed later.
        pytest.param(False, id="install-landed"),
        # The 2026-09-27 apply: uv unlinked the old entrypoints, then the install died.
        pytest.param(True, id="install-died"),
    ],
)
def test_a_rollback_puts_a_restored_tools_entrypoints_back_to_the_pre_apply_set(
    apply_repo: Path, tmp_path: Path, is_install_failing: bool
) -> None:
    # The tool's environment is copied aside and restored, but its entrypoints live in
    # the bin directory beside every other tool's. Restoring the directory alone leaves
    # the entrypoint the apply added dangling into it (and every later reinstall refused
    # over it), and after an install that died, none of the old ones at all.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    uv = _mngr_tool_with_scripts(apply_repo, tmp_path, runner)
    uv.is_failing_next = is_install_failing
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    assert uv.entrypoints_into_environment() == {update_layout.MNGR_EXECUTABLE: True}


def test_a_reinstall_clears_an_entrypoint_an_earlier_rollback_left_dangling(
    apply_repo: Path, tmp_path: Path
) -> None:
    # A workspace an older rollback already left with a link into the tool that its
    # receipt does not list: uv refuses to overwrite it once the rebuilt environment
    # has its script again, so every apply failed until the link was deleted by hand.
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    uv = _mngr_tool_with_scripts(apply_repo, tmp_path, runner)
    (uv.bin_dir / _ADDED_SCRIPT).symlink_to(uv.environment / "bin" / _ADDED_SCRIPT)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert uv.entrypoints_into_environment() == {
        update_layout.MNGR_EXECUTABLE: True,
        _ADDED_SCRIPT: True,
    }


def test_a_rollback_survives_a_plugin_manifest_it_cannot_read(
    apply_repo: Path, capsys
) -> None:
    # The rollback's own environment rebuild reads the merged tree's plugin
    # manifest. _recover_running_state catches only ApplyFailed and OSError, so
    # a TOMLDecodeError raised while parsing it escaped the rollback, the
    # apply's own handler, and apply_update itself -- leaving a live marker, an
    # unrestored environment and no emergency record, on the one path that is
    # supposed to be the last line of defense.
    (apply_repo / ".venv").mkdir()
    manifest = apply_repo / update_layout.PLUGIN_MANIFEST_PATH
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("[[plugins]\npath = ")
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)  # no tools on PATH
    spawner = _FakeSpawner(output="ImportError: boom", exited=True)

    code = _apply(
        runner,
        _FakeHttp(lambda url: 200 if _is_live(url) else None),
        spawner,
        apply_repo,
    )

    assert code == 2
    assert update_apply_contract.read_marker(apply_repo) is None
    # The reinstall still happened, from the receipt alone.
    assert len([c for c in runner.raw_calls if c[:3] == ["uv", "tool", "install"]]) == 1
    assert "skipping the plugin manifest" in capsys.readouterr().err


def test_the_spawner_captures_both_streams_of_a_real_child(tmp_path: Path) -> None:
    # The capture has to survive a real Popen: stderr is redirected onto
    # stdout's file and the parent closes its handle while the child keeps
    # writing. This models the case that matters -- a backend that dies on
    # import, whose traceback is the whole reason the pre-flight rejected the
    # merge, and which nothing else would ever record.
    output_path = tmp_path / "boot.log"

    spawned = update_runtime.Spawner().spawn(
        [
            sys.executable,
            "-c",
            "import sys; print('on stdout'); print('on stderr', file=sys.stderr)",
        ],
        cwd=str(tmp_path),
        env=dict(os.environ),
        output_path=output_path,
    )
    for _ in range(500):
        if spawned.has_exited():
            break
        time.sleep(0.01)
    spawned.terminate()

    assert spawned.has_exited()
    captured = spawned.read_output()
    assert "on stdout" in captured
    assert "on stderr" in captured


# the version-history ledger (real git)


def _make_real_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "real-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-q", "-m", "Initial workspace commit"],
        cwd=repo,
        check=True,
    )
    return repo


def _head_sha(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit_count(repo: Path) -> int:
    out = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return int(out)


# What an adopted template's first update appends (the update-installed-template
# skill): its heading under ``## Adopted templates``, then the version it is on.
_ADOPTED_TEMPLATE_UPDATE = (
    "\n### weekly-report  --  github.com/acme/weekly-report\n"
    "\n- v2  2026-12-01  Pulled the new chart layout\n"
)


@pytest.mark.parametrize(
    "appended",
    ["", _ADOPTED_TEMPLATE_UPDATE],
    ids=["as-shipped", "after-an-adopted-template-update"],
)
def test_the_starter_this_recreates_is_the_one_the_template_ships(
    appended: str,
) -> None:
    # A deleted ledger is recreated from this constant, meant to be
    # byte-identical to the shipped root file. Nothing else compares the two,
    # so a preamble edited on one side alone would hand a recreated ledger a
    # different header.
    ledger = _WORKSPACE_ROOT / update_ledger._VERSION_HISTORY_REL
    # In a live workspace the ledger holds entries appended since creation.
    # Removing those entries leaves the starter prose and headings.
    if not ledger.exists():
        pytest.skip("no ledger here: older published templates omitted it")
    shipped = ledger.read_text() + appended

    assert _without_ledger_entries(shipped) == _without_ledger_entries(
        update_ledger.VERSION_HISTORY_STARTER
    )


def _without_ledger_entries(text: str) -> list[str]:
    """The ledger's prose and headings, entry lines removed, blank runs
    collapsed and trailing blanks dropped -- what a workspace's appended
    entries leave untouched."""
    kept: list[str] = []
    for line in text.splitlines():
        if line.startswith(("- ", "### ")):
            continue
        if line.strip() == "" and kept and kept[-1] == "":
            continue
        kept.append(line)
    while kept and kept[-1].strip() == "":
        kept.pop()
    return kept


def test_ledger_creates_starter_seeds_origin_and_appends_idempotently(
    tmp_path: Path,
) -> None:
    repo = _make_real_repo(tmp_path)
    merge_sha = _head_sha(repo)
    runner = update_runtime.Runner()

    update_ledger.write_version_history_entry(
        repo, runner, "minds-v0.4.2", merge_sha, _TODAY
    )

    text = (repo / "docs/VERSION_HISTORY.md").read_text()
    lines = text.splitlines()
    workspace_at = lines.index("## Workspace")
    entries = [
        line
        for line in lines[workspace_at + 1 : lines.index("## Migrations")]
        if line.strip()
    ]
    # The origin seed is the FIRST line (the oldest event); the update follows.
    assert entries[0].startswith("- ") and "created from" in entries[0]
    assert "updated to minds-v0.4.2" in entries[1]
    short = merge_sha[:7]
    # Note padded to width 26 ("updated to minds-v0.4.2" is 23 chars -> 3 pad).
    assert entries[1] == f"- {_TODAY}  updated to minds-v0.4.2   {short}"
    # Committed as exactly one file, with the non-marker subject.
    subject = subprocess.run(
        ["git", "log", "-1", "--format=%s"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert subject == "version history: updated to minds-v0.4.2"

    # A retried landing is a no-op: same note + same sha appends nothing and
    # commits nothing.
    commits_before = _commit_count(repo)
    update_ledger.write_version_history_entry(
        repo, runner, "minds-v0.4.2", merge_sha, _TODAY
    )
    assert (repo / "docs/VERSION_HISTORY.md").read_text() == text
    assert _commit_count(repo) == commits_before


def test_the_ledger_commit_skips_hooks_like_the_rollback_commit_does(
    tmp_path: Path,
) -> None:
    # This commit lands after the marker is cleared. A hook refusing it would
    # leave docs/VERSION_HISTORY.md staged, and every later apply and recover
    # would refuse the dirty tree until someone cleaned up by hand.
    repo = _make_real_repo(tmp_path)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text("#!/bin/sh\necho refused >&2\nexit 1\n")
    (hooks / "pre-commit").chmod(0o755)
    _git_in(repo, "config", "core.hooksPath", str(hooks))
    merge_sha = _head_sha(repo)

    update_ledger.write_version_history_entry(
        repo, update_runtime.Runner(), "minds-v0.4.2", merge_sha, _TODAY
    )

    assert _git_in(repo, "log", "-1", "--format=%s") == (
        "version history: updated to minds-v0.4.2"
    )
    assert _git_in(repo, "status", "--porcelain") == ""


def test_a_ledger_commit_that_fails_leaves_the_file_unstaged_and_named(
    apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(
        ("git", "commit"),
        subprocess.CalledProcessError(128, ["git", "commit"], stderr="index.lock"),
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert runner.ran("git", "reset", "-q", "--", "docs/VERSION_HISTORY.md")
    err = capsys.readouterr().err
    assert "could not be recorded" in err
    assert "docs/VERSION_HISTORY.md as an unstaged working-tree change" in err


def test_ledger_origin_names_the_release_when_one_is_reachable(tmp_path: Path) -> None:
    repo = _make_real_repo(tmp_path)
    subprocess.run(["git", "tag", "minds-v0.1.0"], cwd=repo, check=True)
    # A later commit ON TOP of the tagged base -- describe (reachability) must
    # still resolve the tag; a --points-at lookup would come up empty.
    subprocess.run(
        ["git", "commit", "--allow-empty", "-q", "-m", "some ordinary work"],
        cwd=repo,
        check=True,
    )
    merge_sha = _head_sha(repo)

    update_ledger.write_version_history_entry(
        repo, update_runtime.Runner(), "minds-v0.2.0", merge_sha, _TODAY
    )

    text = (repo / "docs/VERSION_HISTORY.md").read_text()
    assert "created from minds-v0.1.0" in text


def test_ledger_origin_takes_this_workspaces_own_creation_not_an_ancestors(
    tmp_path: Path,
) -> None:
    """The template repo is itself developed from workspaces.

    A full-history clone therefore carries bootstrap markers older than this
    workspace's own, and seeding from one of those dates the agent to a
    stranger's creation and names the release that stranger started from.
    """
    repo = _make_real_repo(tmp_path)
    subprocess.run(["git", "tag", "minds-v0.1.0"], cwd=repo, check=True)
    ancestor_marker = _head_sha(repo)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-q", "-m", "Template release five"],
        cwd=repo,
        check=True,
    )
    subprocess.run(["git", "tag", "minds-v0.5.0"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-q", "-m", "Initial workspace commit"],
        cwd=repo,
        check=True,
    )
    own_marker = _head_sha(repo)

    update_ledger.write_version_history_entry(
        repo, update_runtime.Runner(), "minds-v0.6.0", own_marker, _TODAY
    )

    text = (repo / "docs/VERSION_HISTORY.md").read_text()
    origin = next(line for line in text.splitlines() if "created from" in line)
    assert "minds-v0.5.0" in origin and own_marker[:7] in origin
    assert "minds-v0.1.0" not in text
    assert ancestor_marker[:7] not in text


def test_apply_writes_the_ledger_and_runs_env_converge_post_success(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    ledger = apply_repo / "docs/VERSION_HISTORY.md"
    assert ledger.exists()
    assert "updated to minds-v0.4.2" in ledger.read_text()
    assert runner.ran("git", "add", "docs/VERSION_HISTORY.md")
    assert runner.ran("uv", "run", "--no-sync", "env-converge", "upgrade")
    # The converge comes after the ledger commit: it is post-success bookkeeping.
    add_index = runner.calls.index(["git", "add", "docs/VERSION_HISTORY.md"])
    converge_index = runner.calls.index(
        ["uv", "run", "--no-sync", "env-converge", "upgrade"]
    )
    assert add_index < converge_index


def test_a_failed_apply_never_writes_the_ledger_or_moves_apt_state(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 2
    assert not (apply_repo / "docs/VERSION_HISTORY.md").exists()
    assert not runner.ran("uv", "run", "--no-sync", "env-converge")


def test_the_apt_upgrade_waits_for_a_still_running_boot_converge(
    apply_repo: Path,
) -> None:
    # The services restart re-runs the one-shot env-converge program, whose unit
    # installs can hold the dpkg lock for minutes; the post-success upgrade polls
    # it to EXITED before its own apt steps run.
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(
        ("supervisorctl", "status", "env-converge"),
        [
            _Result(stdout="env-converge   RUNNING   pid 610, uptime 0:00:05"),
            _Result(stdout="env-converge   RUNNING   pid 610, uptime 0:00:15"),
            _Result(stdout="env-converge   EXITED   Oct 28 11:29 PM"),
        ],
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    status_indices = [
        index
        for index, call in enumerate(runner.calls)
        if call[:3] == ["supervisorctl", "status", "env-converge"]
    ]
    converge_index = runner.calls.index(
        ["uv", "run", "--no-sync", "env-converge", "upgrade"]
    )
    assert len(status_indices) == 3
    assert status_indices[-1] < converge_index


def test_env_converge_failure_is_a_warning_not_a_rollback(
    apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(
        ("uv", "run", "--no-sync", "env-converge"),
        _Result(returncode=1, stderr="no network"),
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    err = capsys.readouterr().err
    assert "env-converge upgrade` failed" in err
    assert not runner.ran("git", "checkout", _ROLLBACK, "--")


def test_an_env_converge_that_cannot_be_spawned_is_a_warning_not_a_traceback(
    apply_repo: Path, capsys
) -> None:
    # Post-success bookkeeping: an update that landed healthy must not turn
    # into a non-zero exit because `uv` could not be resolved afterwards.
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(
        ("uv", "run", "--no-sync", "env-converge"), FileNotFoundError("uv: not found")
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    err = capsys.readouterr().err
    assert "env-converge upgrade` failed" in err
    assert "uv: not found" in err


# the stopped agents' upgrade once an update lands or is rolled back

_UPGRADE_STOPPED_A = [
    "mngr",
    "upgrade",
    "agent-a",
    "--on-error",
    "continue",
    "--format",
    "jsonl",
]


def _lists_agent_a_stopped(runner: _RecordingRunner) -> None:
    """Have ``runner``'s ``mngr list`` show chat ``agent-a`` stopped and the services agent running."""
    runner.respond(
        ("mngr", "list"),
        _Result(
            stdout="agent-services|system-services|RUNNING|true||||||\n"
            "agent-a|a|STOPPED||true|||||\n"
        ),
    )


def _seen_at_upgrade(
    runner: _RecordingRunner, look: Callable[[], object]
) -> list[object]:
    """What ``look`` returns each time ``runner`` runs ``mngr upgrade``, filled in as it runs."""
    seen: list[object] = []
    observe = runner.on_command

    def on_command(argv: list[str]) -> None:
        if argv[:2] == ["mngr", "upgrade"]:
            seen.append(look())
        if observe is not None:
            observe(argv)

    runner.on_command = on_command
    return seen


def test_a_landed_apply_upgrades_the_stopped_agents_with_the_mngr_it_installed(
    apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)
    runner.respond(
        ("mngr", "upgrade"),
        _Result(
            stdout='{"event": "agent_upgraded", "agent_id": "agent-a", "agent_name": "a", '
            '"plan": "LEAVE_STOPPED"}\n'
        ),
    )
    is_marker_up_at_upgrade = _seen_at_upgrade(
        runner, lambda: _marker_exists(apply_repo)
    )

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert runner.argvs_starting("mngr", "upgrade") == [_UPGRADE_STOPPED_A]
    assert is_marker_up_at_upgrade == [False]
    upgrade_index = runner.calls.index(_UPGRADE_STOPPED_A)
    assert runner.calls.index(list(_RESTART)) < upgrade_index
    assert runner.calls.index(runner.argvs_starting("uv", "tool", "install")[-1]) < (
        upgrade_index
    )
    assert runner.cwds_of("mngr", "upgrade") == [str(apply_repo)]
    assert "agent upgrade: upgraded a (stopped)\n" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name_status", "is_upgraded"),
    [
        (_BACKEND_MANIFEST_DIFF, True),
        (_APP_PYPROJECT_DIFF, True),
        (_FRONTEND_DIFF, False),
        (_DOCS_DIFF, False),
    ],
    ids=["backend-manifest", "app-pyproject", "frontend", "docs"],
)
def test_only_an_apply_that_re_synced_the_venv_upgrades_the_stopped_agents(
    apply_repo: Path, name_status: str, is_upgraded: bool
) -> None:
    runner = _apply_runner(name_status, apply_repo)
    _lists_agent_a_stopped(runner)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert runner.ran("mngr", "upgrade") is is_upgraded


@pytest.mark.parametrize(
    ("command", "outcome"),
    [
        (("mngr", "upgrade"), _Result(returncode=1, stderr="Traceback: boom\n")),
        (("mngr", "upgrade"), subprocess.TimeoutExpired(_UPGRADE_STOPPED_A, 60.0)),
        (("mngr", "upgrade"), FileNotFoundError("mngr: not found")),
        (("mngr", "list"), _Result(returncode=1, stderr="Traceback: boom\n")),
    ],
    ids=["upgrade-exit-1", "upgrade-timed-out", "upgrade-missing-mngr", "list-exit-1"],
)
def test_a_stopped_agent_upgrade_that_fails_leaves_the_landed_apply_as_it_was(
    apply_repo: Path, capsys, command: tuple[str, ...], outcome: object
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)
    runner.respond(command, outcome)

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 0
    assert len(runner.argvs_starting(*_RESTART)) == 1
    assert not runner.ran("git", "checkout", _ROLLBACK, "--")
    assert not _marker_exists(apply_repo)
    assert (apply_repo / "docs/VERSION_HISTORY.md").exists()
    assert runner.ran("uv", "run", "--no-sync", "env-converge", "upgrade")
    err = capsys.readouterr().err
    assert "warning: agent upgrade:" in err
    assert err.rstrip().endswith(
        "applied: the update is landed and the live workspace is confirmed healthy."
    )


def test_an_apply_that_rolls_back_before_landing_upgrades_no_agent(
    apply_repo: Path,
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)
    restarts = {"seen": 0}

    def responder(url: str) -> int | None:
        if not _is_live(url):
            return 200
        return 200 if restarts["seen"] >= 2 else 500

    def count_restarts(argv: list[str]) -> None:
        if tuple(argv[:4]) == _RESTART:
            restarts["seen"] += 1

    runner.on_command = count_restarts

    assert _apply(runner, _FakeHttp(responder), _FakeSpawner(), apply_repo) == 2

    assert not runner.ran("mngr", "list")
    assert not runner.ran("mngr", "upgrade")


# recover


def _recover(
    runner: _RecordingRunner,
    http: _FakeHttp,
    repo_root: Path,
    *,
    if_stale: bool = False,
    grace_seconds: float = 600.0,
    no_restart: bool = False,
    now: Callable[[], float] = lambda: 10_000.0,
    is_pid_live: Callable[[int], bool] = lambda pid: False,
) -> int:
    # The rollback commit's "is anything staged" question: the restore has
    # staged the reverted paths by then.
    runner.respond(("git", "diff", "--cached", "--quiet"), _Result(returncode=1))
    return update_apply.recover(
        repo_root,
        if_stale=if_stale,
        grace_seconds=grace_seconds,
        no_restart=no_restart,
        runner=runner,
        http=http,
        sleeper=lambda _s: None,
        base_url=_LIVE_BASE,
        now=now,
        is_pid_live=is_pid_live,
    )


@pytest.mark.parametrize(
    ("has_marker", "is_pid_live", "now", "does_act"),
    [
        (False, False, 10_000.0, False),
        (True, True, 10_000.0, False),
        (True, False, 1000.0 + 60.0, False),
        (True, False, 10_000.0, True),
    ],
    ids=[
        "no-marker",
        "process-still-live",
        "within-the-grace-period",
        "dead-and-stale",
    ],
)
def test_recover_if_stale_acts_only_on_a_marker_that_is_really_stale(
    apply_repo: Path, has_marker: bool, is_pid_live: bool, now: float, does_act: bool
) -> None:
    # The unattended guard runs from cron every five minutes forever, so it has
    # to be a silent no-op in every normal state: a marker whose process is
    # still alive is a healthy apply mid-motion, and one that only just died is
    # the DRI agent's window to re-run the idempotent apply itself.
    if has_marker:
        _plant_marker(apply_repo)  # updated_at = 1000.0
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(
        runner,
        _FakeHttp(_all_healthy),
        apply_repo,
        if_stale=True,
        now=lambda: now,
        is_pid_live=lambda pid: is_pid_live,
    )

    assert code == 0
    if does_act:
        assert runner.ran("git", "checkout", _ROLLBACK, "--")
        assert runner.ran("git", "commit", "--no-verify")
        assert not _marker_exists(apply_repo)
    else:
        assert runner.calls == []
        assert _marker_exists(apply_repo) is has_marker


def test_explicit_recover_refuses_a_live_apply(apply_repo: Path, capsys) -> None:
    _plant_marker(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(
        runner, _FakeHttp(_all_healthy), apply_repo, is_pid_live=lambda pid: True
    )

    assert code == 1
    assert "still running" in capsys.readouterr().err
    assert runner.calls == []


def test_recover_claims_the_marker_with_its_own_pid_before_touching_the_tree(
    apply_repo: Path,
) -> None:
    # The apply's own concurrency check reads the marker's pid: a DRI agent
    # re-running the apply during a cron recover would find the dead apply's
    # pid, adopt the marker, and merge on top of the half-restored tree.
    _plant_snapshotted_marker(apply_repo, pid=12345)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    pid_at_restore: list[int] = []

    def observe(argv: list[str]) -> None:
        if argv[:2] == ["git", "checkout"] and not pid_at_restore:
            marker = update_apply_contract.read_marker(apply_repo)
            assert marker is not None
            pid_at_restore.append(marker.pid)

    runner.on_command = observe

    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo) == 0

    assert pid_at_restore == [os.getpid()]


def test_recover_restores_snapshots_and_restarts_when_the_apply_had(
    apply_repo: Path,
) -> None:
    _plant_snapshotted_marker(apply_repo, live_service_restarted=True)
    # Wreck the bundle, as a kill mid-build leaves it.
    shutil.rmtree(apply_repo / _SHELL_BUNDLE.static_dir)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo)

    assert code == 0
    assert _bundle_exists(apply_repo)  # restored by copy, not rebuilt
    assert not runner.ran("npm")
    assert runner.ran(*_RESTART)  # the apply had restarted, so recovery must
    assert not _marker_exists(apply_repo)


def _write_program(repo_root: Path, name: str, *, autostart: bool) -> None:
    dropins = repo_root / update_layout.SUPERVISORD_DROPIN_DIR
    dropins.mkdir(parents=True, exist_ok=True)
    (dropins / f"{name}.conf").write_text(
        f"[program:{name}]\ncommand=sleep 70913\n"
        f"autostart={'true' if autostart else 'false'}  ; started by hand\n"
    )


@dataclass
class _RestartStopsRunner(_RecordingRunner):
    """``supervisorctl status`` (all programs) answers ``before`` until the services
    restart has run and ``after`` from then on, as supervisord does once a restart
    has replaced it; the settled verdict's per-program status keeps its canned answer."""

    before: str = ""
    after: str = ""

    def _canned_result(self, argv_list: list[str]) -> _Result:
        if argv_list == ["supervisorctl", "status"]:
            return _Result(
                returncode=3, stdout=self.after if self.ran(*_RESTART) else self.before
            )
        return super()._canned_result(argv_list)


def _restart_stops_runner(
    repo_root: Path, before: str, after: str
) -> _RestartStopsRunner:
    runner = _RestartStopsRunner(repo_root=repo_root, before=before, after=after)
    for prefix, result in _apply_runner(_SETTINGS_DIFF, repo_root)._responses.items():
        runner.respond(prefix, result)
    return runner


# supervisorctl names a program in a [group:...] by ``<group>:<program>``.
_STATUS_BEFORE_RESTART = (
    "vote                             RUNNING   pid 811, uptime 3 days, 2:01:13\n"
    "jobs:poller                      RUNNING   pid 814, uptime 3 days, 2:01:13\n"
    "screen-stack:screen-xorg         RUNNING   pid 812, uptime 0:10:00\n"
    "nightly                          RUNNING   pid 813, uptime 3 days, 2:01:13\n"
    "idle                             STOPPED   Dec 10 09:00 AM\n"
)
_STATUS_AFTER_RESTART = (
    "vote                             STOPPED   Not started\n"
    "jobs:poller                      STOPPED   Not started\n"
    "screen-stack:screen-xorg         STOPPED   Not started\n"
    "nightly                          RUNNING   pid 905, uptime 0:00:40\n"
    "idle                             STOPPED   Not started\n"
)


def _write_programs_a_restart_leaves_stopped(repo_root: Path) -> None:
    """Two hand-started programs (one in a group), one the Screen starts on demand, one
    supervisord starts at boot, and one that was never running."""
    _write_program(repo_root, "vote", autostart=False)
    _write_program(repo_root, "poller", autostart=False)
    _write_program(repo_root, "screen-xorg", autostart=False)
    _write_program(repo_root, "nightly", autostart=True)
    _write_program(repo_root, "idle", autostart=False)
    # The Screen's real manifest, so the test reads its stack where the manifest declares it.
    screen_manifest = (
        Path(update_layout.APPS_DIR) / "screen" / update_layout.MANIFEST_FILENAME
    )
    (repo_root / screen_manifest).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_WORKSPACE_ROOT / screen_manifest, repo_root / screen_manifest)


def test_an_apply_starts_again_a_program_the_restart_left_stopped(
    apply_repo: Path, capsys
) -> None:
    # The restart replaces supervisord, which starts only autostart=true programs: a
    # program someone started by hand would stay off with nothing saying so.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    runner = _restart_stops_runner(
        apply_repo, _STATUS_BEFORE_RESTART, _STATUS_AFTER_RESTART
    )
    # A start can take minutes, so it comes last: the marker is already down (a kill then
    # cannot roll back an update that settled healthy) and the view already refreshed.
    refresh = (
        "uv",
        "run",
        "--no-sync",
        str(apply_repo / update_probes._REFRESH_SCRIPT),
    )
    state_at_start: list[tuple[bool, bool]] = []
    runner.on_command = lambda argv: (
        state_at_start.append((_marker_exists(apply_repo), runner.ran(*refresh)))
        if argv[:2] == ["supervisorctl", "start"]
        else None
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert runner.argvs_starting("supervisorctl", "start") == [
        ["supervisorctl", "start", "jobs:poller"],
        ["supervisorctl", "start", "vote"],
    ]
    assert state_at_start == [(False, True), (False, True)]
    assert "started jobs:poller, vote again" in capsys.readouterr().err


def test_an_apply_names_a_program_it_could_not_start_again_and_still_lands(
    apply_repo: Path, capsys
) -> None:
    _write_programs_a_restart_leaves_stopped(apply_repo)
    runner = _restart_stops_runner(
        apply_repo, _STATUS_BEFORE_RESTART, _STATUS_AFTER_RESTART
    )
    runner.respond(
        ("supervisorctl", "start", "vote"),
        _Result(returncode=7, stdout="vote: ERROR (spawn error)"),
    )
    runner.respond(
        ("supervisorctl", "status", "vote"),
        _Result(returncode=3, stdout="vote   FATAL   Exited too quickly\n"),
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert (
        "could not start vote: vote: ERROR (spawn error) (supervisord reports it FATAL)"
        in capsys.readouterr().err
    )
    assert not _marker_exists(apply_repo)


def test_an_apply_counts_a_program_supervisords_retry_brings_up_as_started(
    apply_repo: Path, capsys
) -> None:
    # supervisorctl answers a start whose first spawn exits early with a spawn error, while
    # supervisord spawns it again; warning about it would send someone after a program
    # that is already running.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    runner = _restart_stops_runner(
        apply_repo, _STATUS_BEFORE_RESTART, _STATUS_AFTER_RESTART
    )
    runner.respond(
        ("supervisorctl", "start", "vote"),
        _Result(returncode=7, stdout="vote: ERROR (spawn error)"),
    )
    runner.respond(
        ("supervisorctl", "status", "vote"),
        [
            _Result(returncode=3, stdout="vote   BACKOFF   Exited too quickly\n"),
            _Result(stdout="vote   RUNNING   pid 977, uptime 0:00:02\n"),
        ],
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    err = capsys.readouterr().err
    assert "started jobs:poller, vote again" in err
    assert "could not start" not in err


def test_an_apply_names_a_program_file_it_cannot_read_and_still_starts_the_rest(
    apply_repo: Path, capsys
) -> None:
    # The update has already settled healthy by then: a file that is not UTF-8 must not
    # roll it back, and the programs it declares are not started, so the output says so.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    unreadable = apply_repo / update_layout.SUPERVISORD_DROPIN_DIR / "vote.conf"
    unreadable.write_bytes(b"[program:vote]\ncommand=caf\xe9\nautostart=false\n")
    runner = _restart_stops_runner(
        apply_repo, _STATUS_BEFORE_RESTART, _STATUS_AFTER_RESTART
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert runner.argvs_starting("supervisorctl", "start") == [
        ["supervisorctl", "start", "jobs:poller"],
    ]
    assert f"could not read {unreadable}" in capsys.readouterr().err


def test_an_apply_that_cannot_read_what_was_running_says_so_and_still_lands(
    apply_repo: Path, capsys
) -> None:
    # supervisord gave no status before the restart: what it stops cannot be started
    # again, so the output has to say what may be left stopped.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    runner = _restart_stops_runner(apply_repo, "", _STATUS_AFTER_RESTART)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert not runner.ran("supervisorctl", "start")
    assert "supervisorctl gave no status before the restart" in capsys.readouterr().err


def test_recover_starts_again_what_the_interrupted_apply_found_running(
    apply_repo: Path,
) -> None:
    # The list is taken before the restart and kept on the marker, so the rollback of
    # an apply killed after its restart still knows what was running before it.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    _plant_snapshotted_marker(apply_repo, live_service_restarted=True)
    marker = update_apply_contract.read_marker(apply_repo)
    assert marker is not None
    marker.programs_started_before_restart = [
        "jobs:poller",
        "nightly",
        "screen-stack:screen-xorg",
        "vote",
    ]
    update_apply_contract.write_marker(marker, apply_repo, now=lambda: 1000.0)
    runner = _restart_stops_runner(apply_repo, "", _STATUS_AFTER_RESTART)

    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo) == 0

    assert runner.argvs_starting("supervisorctl", "start") == [
        ["supervisorctl", "start", "jobs:poller"],
        ["supervisorctl", "start", "vote"],
    ]


def test_a_boot_time_rollback_leaves_what_was_running_for_the_recovery_guard(
    apply_repo: Path, capsys
) -> None:
    # The boot path rolls back before supervisord runs, so it cannot start anything: the
    # guard's later pass starts what was running before the restart, once supervisord answers.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    _plant_snapshotted_marker(apply_repo, live_service_restarted=True)
    marker = update_apply_contract.read_marker(apply_repo)
    assert marker is not None
    marker.programs_started_before_restart = [
        "jobs:poller",
        "nightly",
        "screen-stack:screen-xorg",
        "vote",
    ]
    update_apply_contract.write_marker(marker, apply_repo, now=lambda: 1000.0)

    booting = _restart_stops_runner(apply_repo, "", "")
    assert _recover(booting, _FakeHttp(_all_healthy), apply_repo, no_restart=True) == 0
    assert not booting.ran("supervisorctl", "start")

    not_yet_up = _restart_stops_runner(apply_repo, "", "")
    assert _recover(not_yet_up, _FakeHttp(_all_healthy), apply_repo, if_stale=True) == 0
    assert not not_yet_up.ran("supervisorctl", "start")

    up = _restart_stops_runner(apply_repo, _STATUS_AFTER_RESTART, "")
    assert _recover(up, _FakeHttp(_all_healthy), apply_repo, if_stale=True) == 0
    assert up.argvs_starting("supervisorctl", "start") == [
        ["supervisorctl", "start", "jobs:poller"],
        ["supervisorctl", "start", "vote"],
    ]
    assert "started jobs:poller, vote again" in capsys.readouterr().err

    again = _restart_stops_runner(apply_repo, _STATUS_AFTER_RESTART, "")
    assert _recover(again, _FakeHttp(_all_healthy), apply_repo, if_stale=True) == 0
    assert not again.ran("supervisorctl", "start")


def test_an_apply_drops_a_list_an_earlier_boot_time_rollback_left(
    apply_repo: Path,
) -> None:
    # A tree whose recovery guard predates the list never reads or removes it, so the next
    # apply's own list, taken from what is running now, replaces it.
    _write_programs_a_restart_leaves_stopped(apply_repo)
    update_program_restore.record_programs_to_start_again(apply_repo, ["idle"])
    runner = _restart_stops_runner(
        apply_repo, _STATUS_BEFORE_RESTART, _STATUS_AFTER_RESTART
    )

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert update_program_restore.read_programs_to_start_again(apply_repo) is None
    assert ["supervisorctl", "start", "idle"] not in runner.calls


def test_recover_no_restart_restores_disk_state_only(apply_repo: Path) -> None:
    _plant_snapshotted_marker(
        apply_repo, live_service_restarted=True, provisioner_ran=True
    )
    shutil.rmtree(apply_repo / _SHELL_BUNDLE.static_dir)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy)

    code = _recover(runner, http, apply_repo, no_restart=True)

    assert code == 0
    assert _bundle_exists(apply_repo)
    # Boot path: no restarts, no probes -- nothing is running yet. The
    # provisioner re-run still happens (it repairs the global toolchain).
    assert not runner.ran("mngr")
    assert http.get_urls == [] and http.page_urls == []
    assert runner.ran(*_PROVISION)
    # Forced past the provision guard, whose marker the rolled-back tree matches.
    provisioner_env = runner.envs[runner.calls.index(list(_PROVISION))]
    assert provisioner_env is not None and provisioner_env["PROVISION_FORCE"] == "1"
    assert not _marker_exists(apply_repo)


def test_recover_no_restart_removes_the_bundle_a_pre_split_tree_does_not_serve(
    apply_repo: Path,
) -> None:
    # The boot path lands on the same workspace-less tree as the live rollback: the chat
    # bundle the forward build wrote is neither tracked nor ignored there, so it has to
    # go, or the rolled-back tree is dirty and every later apply is refused.
    _serve_only_the_shell_bundle(apply_repo)
    _plant_snapshotted_marker(apply_repo)
    chat_static = apply_repo / _CHAT_BUNDLE.static_dir
    chat_static.mkdir(parents=True)
    (chat_static / "chat.html").write_text("the bundle the forward build wrote")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    _restore_into_a_pre_split_tree(runner, apply_repo)

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo, no_restart=True)

    assert code == 0
    assert (apply_repo / _SHELL_PAGE).exists()
    assert not chat_static.exists()
    assert not _marker_exists(apply_repo)


def test_recover_no_restart_keeps_the_copies_it_could_not_put_back(
    apply_repo: Path, capsys
) -> None:
    """A copy that would not restore is kept, and the report says so.

    Deleting it would destroy the only remaining way back -- a restore that
    failed for anything but a missing copy leaves the copy sitting right there.
    """
    snapshots_root = (
        apply_repo
        / update_apply_contract.STATE_DIR_REL
        / update_apply_contract.SNAPSHOTS_DIRNAME
    )
    copy = snapshots_root / "bundle"
    copy.mkdir(parents=True)
    (copy / "index.html").write_text("the pre-apply bundle")
    # The restore cannot land: the destination's own parent is a regular file.
    (apply_repo / "blocked").write_text("not a directory")
    _plant_marker(
        apply_repo,
        snapshots=[
            update_apply_contract.SnapshotRecord(
                name="bundle",
                source=str(apply_repo / "blocked" / "static"),
                copy=str(copy),
            )
        ],
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo, no_restart=True)

    # The boot path's emergency: nothing is running to probe, the marker is
    # gone, and the services are about to boot over a non-restored bundle --
    # so the exit code says so and the record is what keeps it visible.
    assert code == 3
    assert not _marker_exists(apply_repo)
    assert (copy / "index.html").read_text() == "the pre-apply bundle"
    err = capsys.readouterr().err
    assert "could not restore: bundle" in err
    assert str(snapshots_root) in err
    # Never the unqualified "the tree and pre-apply state are rolled back".
    assert "pre-apply state is NOT" in err
    record = _read_emergency(apply_repo)
    assert record["dri_agent"] == "the-lead"
    assert "could not restore: bundle" in record["reason"]
    assert record["snapshots_dir"] == str(snapshots_root)


def test_recover_restores_a_copy_an_older_apply_named_its_own_way(
    apply_repo: Path,
) -> None:
    """A marker an older apply wrote names the shell's copy ``bundle``. Recovery puts it back by
    where it came from, so it rebuilds nothing, rather than reading the shell's bundle as having
    no copy and running npm on the way out of a failed apply."""
    snapshots = _plant_snapshotted_marker(apply_repo)
    _plant_marker(apply_repo, snapshots=_named_as_an_older_apply(snapshots))
    (apply_repo / _SHELL_PAGE).write_text("<!doctype html>the update's build")
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo)

    assert code == 0
    assert not runner.ran("npm")
    assert "the update's build" not in (apply_repo / _SHELL_PAGE).read_text()


def test_recover_reaches_the_same_end_state_as_the_in_process_rollback(
    tmp_path: Path,
) -> None:
    def _restore_relevant(calls: list[list[str]]) -> list[list[str]]:
        # The rollback commit's *message* names why (build failure vs
        # interruption) and legitimately differs; the motions must not.
        return [
            c[:3] if c[:3] == ["git", "commit", "--no-verify"] else c
            for c in calls
            if c[:2] in (["git", "checkout"], ["git", "rm"])
            or c[:3] == ["git", "commit", "--no-verify"]
            or c[:1] == ["mngr"]
        ]

    # In-process: a frontend apply whose build fails and rolls back.
    repo_a = tmp_path / "a" / "repo"
    _copy_npm_workspace(repo_a)
    _write_bundle(repo_a)
    runner_a = _apply_runner(_FRONTEND_DIFF, repo_a)
    runner_a.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))
    assert _apply(runner_a, _FakeHttp(_all_healthy), _FakeSpawner(), repo_a) == 2

    # Interrupted: the same apply killed right after its build destroyed the
    # bundle, recovered by `recover` from the marker instead.
    repo_b = tmp_path / "b" / "repo"
    _copy_npm_workspace(repo_b)
    _write_bundle(repo_b)
    _plant_snapshotted_marker(repo_b, phase=update_apply_contract.PHASE_SNAPSHOTTED)
    shutil.rmtree(repo_b / _SHELL_BUNDLE.static_dir)
    runner_b = _apply_runner(_FRONTEND_DIFF, repo_b)
    assert _recover(runner_b, _FakeHttp(_all_healthy), repo_b) == 0

    # Same restore motions, same served bundle back on disk.
    assert _restore_relevant(runner_a.calls) == _restore_relevant(runner_b.calls)
    index_a = (repo_a / _SHELL_PAGE).read_text()
    index_b = (repo_b / _SHELL_PAGE).read_text()
    assert index_a == index_b


def test_recover_reports_an_emergency_when_it_cannot_restore_health(
    apply_repo: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The counterpart of the apply's exit 3: the tree is rolled back but the
    # workspace will not come back healthy. The marker still comes down -- re-
    # running the same failed rollback from cron would not help -- so this exit
    # is the only signal, and the kept snapshots are the operator's way back.
    _plant_snapshotted_marker(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    # The environment is the wrong source for the record's DRI agent, and this
    # is the path that proves it: cron and bootstrap set no MNGR_AGENT_NAME at
    # all, and an agent running `recover` by hand is not the agent whose apply
    # failed. Only the marker knows, and it comes down on this same path.
    monkeypatch.setenv("MNGR_AGENT_NAME", "the-recovering-agent")

    code = _recover(runner, _FakeHttp(lambda _url: 500), apply_repo)

    assert code == 3  # the apply's own emergency code, distinct from exit 1
    err = capsys.readouterr().err
    assert "EMERGENCY" in err
    assert not _marker_exists(apply_repo)
    # The copies outlive the failure: putting one back needs no npm, no
    # registry and no working mngr.
    assert _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).exists()
    record = _read_emergency(apply_repo)
    assert record["dri_agent"] == "the-lead"
    assert _MERGE_REF in record["reason"]


def test_an_emergency_points_at_a_kept_copy_an_older_apply_named_its_own_way(
    apply_repo: Path, capsys
) -> None:
    """The shell's kept copy is the way back when the system interface is down, so the report
    names it wherever a marker an older apply wrote put it."""
    snapshots = _plant_snapshotted_marker(apply_repo)
    _plant_marker(apply_repo, snapshots=_named_as_an_older_apply(snapshots))
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    code = _recover(runner, _FakeHttp(lambda _url: 500), apply_repo)

    assert code == 3
    assert (
        f"the pre-apply system_interface bundle was kept at {_snapshot_copy(apply_repo, 'bundle')}"
        in capsys.readouterr().err
    )


def test_recover_clears_the_emergency_record_when_it_confirms_health(
    apply_repo: Path,
) -> None:
    # The other half of the record's life: a recovery that ends with the live
    # workspace confirmed healthy is exactly the evidence the record is stale.
    _plant_emergency(apply_repo)
    _plant_snapshotted_marker(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo) == 0
    assert not update_apply_contract.emergency_path(apply_repo).exists()


@pytest.mark.parametrize(
    ("frontend_expected", "expected_account"),
    [
        (False, "was not serving a working frontend when that apply began either"),
        (None, "killed before it recorded whether the live UI"),
    ],
    ids=["baseline-broken", "baseline-unmeasured"],
)
def test_recover_without_a_confirmed_frontend_leaves_the_record_standing(
    apply_repo: Path, capsys, frontend_expected: bool | None, expected_account: str
) -> None:
    # An interrupted apply with no working frontend to hold the rollback to is
    # recovered on the backend's health alone -- the frontend is never probed
    # -- so this recovery has no evidence that the state the record describes
    # is over, and its closing line must not sign off on a UI nobody looked
    # at. That line is often the only account of an unattended recovery, and
    # the two ways to get here are not the same account: a baseline measured
    # broken is a UI already down, while an unmeasured one (the apply was
    # killed before the probe, which follows the merge) says nothing about it.
    _plant_emergency(apply_repo)
    _plant_snapshotted_marker(apply_repo, frontend_expected=frontend_expected)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    http = _FakeHttp(_all_healthy, page_responder=_placeholder_page)

    assert _recover(runner, http, apply_repo) == 0
    assert update_apply_contract.emergency_path(apply_repo).exists()
    closing_line = capsys.readouterr().err.strip().splitlines()[-1]
    assert "confirmed healthy" not in closing_line
    assert "cannot confirm it" in closing_line
    assert expected_account in closing_line


def test_recover_keeps_the_marker_when_its_git_cannot_be_spawned(
    apply_repo: Path, capsys
) -> None:
    # Like a failed git command, a git that cannot be spawned leaves the tree
    # mid-motion: report it, keep the marker for the next pass, no traceback.
    _plant_snapshotted_marker(apply_repo)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("git", "checkout"), FileNotFoundError("git: not found"))

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo)

    assert code == 1
    assert "git: not found" in capsys.readouterr().err
    assert _marker_exists(apply_repo)


def test_recover_that_finds_a_working_ui_over_a_broken_baseline_clears_the_record(
    apply_repo: Path, capsys
) -> None:
    # The baseline only decides what the rollback is held to, not what it may
    # observe: a UI that works after the rollback is the evidence the record
    # is stale, even when the apply began over a broken one.
    _plant_emergency(apply_repo)
    _plant_snapshotted_marker(apply_repo, frontend_expected=False)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo) == 0

    assert not update_apply_contract.emergency_path(apply_repo).exists()
    assert "confirmed healthy" in capsys.readouterr().err.strip().splitlines()[-1]


def test_recover_provisioner_failure_still_counts_as_recovered(
    apply_repo: Path, capsys
) -> None:
    _plant_snapshotted_marker(apply_repo, provisioner_ran=True)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("bash",), _Result(returncode=1, stderr="no network"))

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo)

    assert code == 0
    err = capsys.readouterr().err
    assert "still counts as recovered" in err
    assert not _marker_exists(apply_repo)


@pytest.mark.parametrize("no_restart", [False, True], ids=["live", "boot"])
def test_a_hung_provisioner_does_not_wedge_recovery(
    apply_repo: Path, capsys, no_restart: bool
) -> None:
    # Both recovery re-runs used to call bash directly with no budget: a
    # provisioner that hung (rather than failed) wedged recovery for good, and
    # on the cron path held the flock forever. They go through the same
    # bounded runner as the forward run, and a hang is a named failure that
    # still counts as recovered.
    _plant_snapshotted_marker(apply_repo, provisioner_ran=True)
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(
        ("bash",), subprocess.TimeoutExpired(cmd="bash setup_system.sh", timeout=1800)
    )

    code = _recover(runner, _FakeHttp(_all_healthy), apply_repo, no_restart=no_restart)

    assert code == 0
    assert not _marker_exists(apply_repo)
    assert "did not finish within" in capsys.readouterr().err
    provisioner_timeouts = [
        timeout
        for argv, timeout in zip(runner.calls, runner.timeouts)
        if tuple(argv[: len(_PROVISION)]) == _PROVISION
    ]
    assert provisioner_timeouts == [update_environment._PROVISIONER_TIMEOUT_SECONDS]


# recover: an apply killed inside `git merge` (real git)


def _git_in(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _repo_left_mid_merge(tmp_path: Path, *, is_conflicting: bool) -> tuple[Path, str]:
    """A real repo left exactly as an apply killed inside ``git merge`` leaves one.

    ``git merge`` writes MERGE_HEAD before it resolves anything, so the merge is
    staged in the index while HEAD is still the rollback point. Returns the repo
    and that rollback point.
    """
    repo = _make_real_repo(tmp_path)
    (repo / "shared.txt").write_text("base\n")
    # As in a real workspace, where the marker this test writes lives under the
    # gitignored data/ tree rather than showing up as an uncommitted change.
    (repo / ".gitignore").write_text("data/\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "base")
    local_branch = _git_in(repo, "rev-parse", "--abbrev-ref", "HEAD")

    _git_in(repo, "checkout", "-q", "-b", "worker")
    upstream_file = "shared.txt" if is_conflicting else "from-upstream.txt"
    (repo / upstream_file).write_text("upstream\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "upstream change")

    _git_in(repo, "checkout", "-q", local_branch)
    (repo / "shared.txt").write_text("local\n")
    _git_in(repo, "commit", "-q", "-am", "local change")
    rollback_to = _head_sha(repo)

    # The kill: the merge is staged, no merge commit was ever created.
    subprocess.run(
        ["git", "merge", "--no-commit", "--no-ff", "worker"],
        cwd=repo,
        capture_output=True,
    )
    assert _git_in(repo, "rev-parse", "--verify", "--quiet", "MERGE_HEAD")
    assert _head_sha(repo) == rollback_to
    return repo, rollback_to


def _write_interrupted_marker(
    repo: Path,
    *,
    rollback_to: str,
    merge_ref: str,
    target_ref: str | None,
    ff_only: bool,
    phase: str,
) -> None:
    """Write the marker an apply killed at ``phase`` leaves in a real repo."""
    update_apply_contract.write_marker(
        update_apply_contract.ApplyMarker(
            dri_agent="the-lead",
            rollback_to=rollback_to,
            merge_ref=merge_ref,
            target_ref=target_ref,
            ff_only=ff_only,
            worker_tree=None,
            phase=phase,
            pid=12345,
            started_at=1.0,
            updated_at=1.0,
        ),
        repo,
        now=lambda: 2.0,
    )


def _recover_boot_path(repo: Path) -> int:
    """``recover --no-restart``: the boot path, which touches only disk state."""
    return update_apply.recover(
        repo,
        if_stale=False,
        grace_seconds=600.0,
        no_restart=True,
        runner=update_runtime.Runner(),
        http=_FakeHttp(_all_healthy),
        sleeper=lambda _s: None,
        base_url=_LIVE_BASE,
    )


@pytest.mark.parametrize("is_conflicting", [False, True])
def test_recover_aborts_a_merge_killed_before_it_committed(
    tmp_path: Path, is_conflicting: bool
) -> None:
    """A staged-but-uncommitted merge must be aborted, never committed.

    Committing on top of one makes git turn that commit into *the merge commit*,
    so the rollback would land the very merge it exists to undo -- and under a
    subject ``_has_rollback_since`` then reads as "already rolled back", which
    refuses every retry. The conflicting variant cannot be committed at all, so
    without the abort recovery never makes progress.
    """
    repo, rollback_to = _repo_left_mid_merge(tmp_path, is_conflicting=is_conflicting)
    _write_interrupted_marker(
        repo,
        rollback_to=rollback_to,
        merge_ref="worker",
        target_ref=None,
        ff_only=False,
        phase=update_apply_contract.PHASE_STARTED,
    )

    assert _recover_boot_path(repo) == 0

    assert _head_sha(repo) == rollback_to
    assert (repo / "shared.txt").read_text() == "local\n"
    assert not (repo / "from-upstream.txt").exists()
    assert _git_in(repo, "status", "--porcelain") == ""
    # The merge is genuinely undone, not landed under the rollback's subject.
    assert (
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", "worker", "HEAD"], cwd=repo
        ).returncode
        != 0
    )
    assert not _marker_exists(repo)


def test_recover_with_nothing_to_restore_commits_nothing_over_an_untracked_file(
    tmp_path: Path,
) -> None:
    # An apply killed before its merge landed leaves the tree already at the
    # rollback point, so there is nothing to commit -- and an untracked file
    # (any stray file in the workspace) must not turn that into a failed
    # `git commit` that keeps the marker, and so re-fails recovery, every boot.
    repo = _make_real_repo(tmp_path)
    (repo / ".gitignore").write_text("data/\n")
    _git_in(repo, "add", "-A")
    _git_in(repo, "commit", "-q", "-m", "base")
    (repo / "stray-notes.txt").write_text("untracked\n")
    rollback_to = _head_sha(repo)
    commits_before = _commit_count(repo)
    _write_interrupted_marker(
        repo,
        rollback_to=rollback_to,
        merge_ref="worker",
        target_ref=None,
        ff_only=True,
        phase=update_apply_contract.PHASE_STARTED,
    )

    assert _recover_boot_path(repo) == 0

    assert not _marker_exists(repo)
    assert _commit_count(repo) == commits_before
    assert (repo / "stray-notes.txt").exists()


def test_recovering_an_interrupted_update_records_the_release_it_rolled_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Recovery at boot runs the workspace's own copy of the apply, not the target's,
    # so it has to write the record too for the next pass to find the rollback by it.
    history = _UpdateHistory(tmp_path)
    (history.repo / ".gitignore").write_text("data/\n")
    _git_in(history.repo, "add", "-A")
    _git_in(history.repo, "commit", "-q", "-m", "Ignore data")
    history.release("minds-v1")
    rollback_to = _head_sha(history.repo)
    history.land("minds-v1")
    _write_interrupted_marker(
        history.repo,
        rollback_to=rollback_to,
        merge_ref="minds-v1",
        target_ref="minds-v1",
        ff_only=True,
        phase=update_apply_contract.PHASE_MERGED,
    )

    assert _recover_boot_path(history.repo) == 0

    rollback = _head_sha(history.repo)
    assert not (history.repo / "minds-v1.txt").exists()
    assert (
        _rolled_back_update(_git_in(history.repo, "log", "-1", "--format=%B"))
        == "minds-v1"
    )
    history.release("minds-v2")
    assert history.pending_rollbacks("minds-v2", capsys) == [rollback]


# run-status (the Imbue Studio app's status contract)


def test_run_status_start_and_verdict_round_trip(tmp_path, monkeypatch) -> None:
    # The whole app-facing contract: `start` records who is running, `verdict`
    # lands the outcome on the same record, and the run's start survives the
    # verdict write (the app tells runs apart by their start).
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-abc123")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.chat_agent_name == "update-abc123"
    assert status.verdict is None
    started_at = status.started_at

    assert (
        update_self.main(
            [
                "run-status",
                "verdict",
                "UPDATED_WITH_REBUILD_ITEMS",
                "--resulting-ref",
                "minds-v0.4.0",
                "--detail",
                "Landed; one rebuild item left.",
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.verdict == "UPDATED_WITH_REBUILD_ITEMS"
    assert status.resulting_ref == "minds-v0.4.0"
    assert status.detail == "Landed; one rebuild item left."
    assert status.verdict_at is not None
    assert status.started_at == started_at


def test_run_status_start_supersedes_the_previous_runs_verdict(
    tmp_path, monkeypatch
) -> None:
    # One file per workspace: a new run's start must overwrite the last run's
    # record outright, or the app would read the old verdict as the new run's.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-old")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    assert (
        update_self.main(
            ["run-status", "verdict", "REFUSED", "--repo-root", str(tmp_path)]
        )
        == 0
    )
    assert (
        update_self.main(
            [
                "run-status",
                "start",
                "--chat",
                "update-new",
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.chat_agent_name == "update-new"
    assert status.verdict is None
    assert status.detail == ""


def test_run_status_verdict_is_recorded_under_the_agent_recording_it(
    tmp_path, monkeypatch, capsys
) -> None:
    # A pass that started and then stopped (a foreign lease, say) leaves its own
    # start in the file. The running pass's verdict must not be filed under that
    # pass's name: the app matches a record to a workspace's row by chat name,
    # so it would discard the verdict and read the real run as having died.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-aborted")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0

    monkeypatch.setenv("MNGR_AGENT_NAME", "update-real")
    assert (
        update_self.main(
            ["run-status", "verdict", "UPDATED", "--repo-root", str(tmp_path)]
        )
        == 0
    )

    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.chat_agent_name == "update-real"
    assert status.verdict == "UPDATED"
    assert "records update-aborted, not update-real" in capsys.readouterr().err


def test_run_status_verdict_without_a_start_still_records(
    tmp_path, monkeypatch
) -> None:
    # A pass that skipped its start (an older skill copy, an agent that missed
    # the step) still owes the app its outcome; the env names the agent.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-late")
    assert (
        update_self.main(
            [
                "run-status",
                "verdict",
                "NEEDS_RECREATION",
                "--in-place-compatible-ref",
                "minds-v0.3.9",
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.chat_agent_name == "update-late"
    assert status.verdict == "NEEDS_RECREATION"
    assert status.in_place_compatible_ref == "minds-v0.3.9"


def test_run_status_start_requires_an_agent_name(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("MNGR_AGENT_NAME", raising=False)
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 1
    assert "no chat agent name" in capsys.readouterr().err
    assert update_apply_contract.read_run_status(tmp_path) is None


def test_read_run_status_ignores_a_corrupt_file(tmp_path, capsys) -> None:
    # Same lenience as the marker: status reporting must never wedge the pass
    # that would overwrite the bad file.
    path = update_apply_contract.run_status_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("not json")
    assert update_apply_contract.read_run_status(tmp_path) is None
    assert "not a valid run status" in capsys.readouterr().err


def test_run_status_hold_and_resume_round_trip(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    assert (
        update_self.main(
            [
                "run-status",
                "hold",
                "--detail",
                "Your dashboard widget has no place in the new layout.",
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    held = update_apply_contract.read_run_status(tmp_path)
    assert held is not None
    assert held.is_holding
    assert held.hold_detail == "Your dashboard widget has no place in the new layout."
    assert held.verdict is None

    assert update_self.main(["run-status", "resume", "--repo-root", str(tmp_path)]) == 0
    resumed = update_apply_contract.read_run_status(tmp_path)
    assert resumed is not None
    assert not resumed.is_holding
    assert resumed.hold_detail == ""
    assert resumed.chat_agent_name == "update-lead"


def test_run_status_delegate_names_the_worker_until_the_verdict(
    tmp_path, monkeypatch
) -> None:
    # The lead's chat sits idle while the worker runs, which the app would
    # otherwise read as "waiting for the user"; the record names the worker
    # so the app can look at it instead, and the verdict takes the name off.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    assert (
        update_self.main(
            ["run-status", "delegate", "update-self", "--repo-root", str(tmp_path)]
        )
        == 0
    )
    delegated = update_apply_contract.read_run_status(tmp_path)
    assert delegated is not None
    assert delegated.worker_agent_name == "update-self"
    assert delegated.chat_agent_name == "update-lead"
    assert delegated.verdict is None

    assert (
        update_self.main(
            ["run-status", "verdict", "UPDATED", "--repo-root", str(tmp_path)]
        )
        == 0
    )
    ended = update_apply_contract.read_run_status(tmp_path)
    assert ended is not None
    assert ended.worker_agent_name is None


def test_run_status_start_clears_the_previous_runs_worker(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    assert (
        update_self.main(
            ["run-status", "delegate", "update-self", "--repo-root", str(tmp_path)]
        )
        == 0
    )
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.worker_agent_name is None


def test_run_status_verdict_clears_a_hold(tmp_path, monkeypatch) -> None:
    # Declining at the hold ends the pass with REFUSED; the record must not
    # keep saying the run is waiting for an answer it already got.
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    assert update_self.main(["run-status", "hold", "--repo-root", str(tmp_path)]) == 0
    assert (
        update_self.main(
            ["run-status", "verdict", "REFUSED", "--repo-root", str(tmp_path)]
        )
        == 0
    )
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.verdict == "REFUSED"
    assert not status.is_holding


def _raw_run_record(repo_root: Path) -> dict[str, object]:
    return json.loads(update_apply_contract.run_status_path(repo_root).read_text())


def test_run_status_start_stamps_the_recurrence_id_only_when_the_lead_has_one(
    tmp_path, monkeypatch
) -> None:
    """The app tells one update from the next in the shared Updates chat by this id alone."""
    root = ["--repo-root", str(tmp_path)]
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-1")
    assert update_self.main(["run-status", "start", *root]) == 0
    assert _raw_run_record(tmp_path)["recurrence_id"] == "recurrence-agent-1"

    monkeypatch.delenv("MINDS_RECURRENCE_ID")
    assert update_self.main(["run-status", "start", *root]) == 0
    assert "recurrence_id" not in _raw_run_record(tmp_path)


def test_every_write_of_the_run_record_keeps_its_recurrence_id(
    tmp_path, monkeypatch
) -> None:
    """The staged copy writes everything after the start, and its process may carry no id."""
    root = ["--repo-root", str(tmp_path)]
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-1")
    assert update_self.main(["run-status", "start", *root]) == 0
    monkeypatch.delenv("MINDS_RECURRENCE_ID")

    for write in (
        ["hold", "--detail", "Your widget has no place in the new layout."],
        ["resume"],
        ["delegate", "update-self"],
    ):
        assert update_self.main(["run-status", *write, *root]) == 0
        assert _raw_run_record(tmp_path)["recurrence_id"] == "recurrence-agent-1"
    _plant_marker(tmp_path, phase=update_apply_contract.PHASE_MERGED)
    assert (
        _raw_run_record(tmp_path)["apply_phase"] == update_apply_contract.PHASE_MERGED
    )
    assert _raw_run_record(tmp_path)["recurrence_id"] == "recurrence-agent-1"
    assert update_self.main(["run-status", "verdict", "UPDATED", *root]) == 0
    assert _raw_run_record(tmp_path)["verdict"] == "UPDATED"
    assert _raw_run_record(tmp_path)["recurrence_id"] == "recurrence-agent-1"


def test_a_writer_with_a_recurrence_id_stamps_a_record_an_older_writer_left_without_one(
    tmp_path, monkeypatch
) -> None:
    """A target older than the field rewrites the record without it mid-run; the next newer
    writer of the same run puts it back."""
    root = ["--repo-root", str(tmp_path)]
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    assert update_self.main(["run-status", "start", *root]) == 0
    assert "recurrence_id" not in _raw_run_record(tmp_path)

    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-1")
    assert update_self.main(["run-status", "hold", *root]) == 0

    record = _raw_run_record(tmp_path)
    assert record["is_holding"] is True
    assert record["recurrence_id"] == "recurrence-agent-1"


def test_a_writer_never_replaces_the_run_records_recurrence_id(
    tmp_path, monkeypatch
) -> None:
    """A critical-app pass in another recurring chat lands through the same apply, whose marker
    mirrors into the update's record."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-1")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0

    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-2")
    _plant_marker(tmp_path, phase=update_apply_contract.PHASE_MERGED)

    record = _raw_run_record(tmp_path)
    assert record["apply_phase"] == update_apply_contract.PHASE_MERGED
    assert record["recurrence_id"] == "recurrence-agent-1"


def test_a_writer_of_another_chat_leaves_a_run_record_without_a_recurrence_id_without_one(
    tmp_path, monkeypatch
) -> None:
    """Only the update's own agent stamps its run's record: a critical-app pass in a routine's
    chat lands through the same apply, whose marker mirrors into the update's record."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0

    monkeypatch.setenv("MNGR_AGENT_NAME", "critical-app-chat")
    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-3")
    _plant_marker(tmp_path, phase=update_apply_contract.PHASE_MERGED)

    record = _raw_run_record(tmp_path)
    assert record["apply_phase"] == update_apply_contract.PHASE_MERGED
    assert "recurrence_id" not in record


def test_run_status_verdict_tells_its_own_run_from_another_by_the_recurrence_id(
    tmp_path, monkeypatch, capsys
) -> None:
    """Every update in the shared chat runs under the name Updates, so the name cannot tell an
    earlier run's record from this run's."""
    root = ["--repo-root", str(tmp_path)]
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-1")
    assert update_self.main(["run-status", "start", *root]) == 0
    _plant_marker(tmp_path)
    update_apply_contract.clear_marker(tmp_path, landed_at=1234.0)

    assert update_self.main(["run-status", "verdict", "UPDATED", *root]) == 0
    own = _raw_run_record(tmp_path)
    assert (own["verdict"], own["applied_at"]) == ("UPDATED", 1234.0)
    assert own["recurrence_id"] == "recurrence-agent-1"

    monkeypatch.setenv("MINDS_RECURRENCE_ID", "recurrence-agent-2")
    assert update_self.main(["run-status", "verdict", "STUCK", *root]) == 0
    fresh = _raw_run_record(tmp_path)
    assert (fresh["verdict"], fresh["applied_at"]) == ("STUCK", None)
    assert fresh["recurrence_id"] == "recurrence-agent-2"
    assert fresh["chat_agent_name"] == "Updates"
    assert "recurrence-agent-1" in capsys.readouterr().err


def _start_run_of_updates(
    repo_root: Path, monkeypatch, recurrence_id: str | None
) -> None:
    """Record a run of the Updates chat, then leave the environment as the dispatcher's cron job
    has it: no agent and no recurrence."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    if recurrence_id is not None:
        monkeypatch.setenv("MINDS_RECURRENCE_ID", recurrence_id)
    assert update_self.main(["run-status", "start", "--repo-root", str(repo_root)]) == 0
    monkeypatch.delenv("MNGR_AGENT_NAME")
    monkeypatch.delenv("MINDS_RECURRENCE_ID", raising=False)


def _dispatchers_stuck_verdict(repo_root: Path, recurrence_id: str) -> int:
    return update_self.main(
        [
            "run-status",
            "verdict",
            "STUCK",
            "--chat",
            "Updates",
            "--recurrence-id",
            recurrence_id,
            "--detail",
            "The update stopped making progress.",
            "--repo-root",
            str(repo_root),
        ]
    )


def test_run_status_verdict_records_the_dispatchers_stuck_on_the_run_of_its_recurrence(
    tmp_path, monkeypatch
) -> None:
    _start_run_of_updates(tmp_path, monkeypatch, "recurrence-agent-1")

    assert _dispatchers_stuck_verdict(tmp_path, "recurrence-agent-1") == 0

    record = _raw_run_record(tmp_path)
    assert record["verdict"] == "STUCK"
    assert record["recurrence_id"] == "recurrence-agent-1"


def test_run_status_verdict_for_another_recurrence_leaves_the_newer_runs_record_alone(
    tmp_path, monkeypatch, capsys
) -> None:
    """The dispatcher closing out a gone run must not mark the run that started since as stuck,
    nor replace its record with a fresh one."""
    _start_run_of_updates(tmp_path, monkeypatch, "recurrence-agent-2")
    before = update_apply_contract.run_status_path(tmp_path).read_bytes()

    assert _dispatchers_stuck_verdict(tmp_path, "recurrence-agent-1") == 1

    assert update_apply_contract.run_status_path(tmp_path).read_bytes() == before
    assert "recurrence-agent-2" in capsys.readouterr().err


def test_run_status_verdict_for_a_recurrence_matches_a_record_with_no_id_by_its_chat(
    tmp_path, monkeypatch
) -> None:
    """A writer older than the field left the run's record without its id."""
    _start_run_of_updates(tmp_path, monkeypatch, None)
    started_at = _raw_run_record(tmp_path)["started_at"]

    assert _dispatchers_stuck_verdict(tmp_path, "recurrence-agent-1") == 0

    record = _raw_run_record(tmp_path)
    assert (record["verdict"], record["started_at"]) == ("STUCK", started_at)
    assert "recurrence_id" not in record


def _write_updates_dispatch(repo_root: Path, recurrence_id: str | None) -> None:
    """The app's last dispatch of an update into the Updates chat, scheduled."""
    dispatch: dict[str, object] = {
        "schema": 1,
        "chat_agent_name": "Updates",
        "chat_id": "agent-updates-chat",
        "started_by": "scheduled",
    }
    if recurrence_id is not None:
        dispatch["recurrence_id"] = recurrence_id
    path = update_apply_contract.last_dispatch_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dispatch))


@pytest.mark.parametrize(
    ("dispatched_recurrence_id", "run_recurrence_id", "expected"),
    [
        ("recurrence-agent-1", "recurrence-agent-1", "scheduled"),
        ("recurrence-agent-1", "recurrence-agent-2", "unknown"),
        (None, "recurrence-agent-2", "scheduled"),
        ("recurrence-agent-1", None, "scheduled"),
    ],
)
def test_run_status_started_by_matches_the_last_dispatch_by_the_recurrence_id(
    tmp_path,
    monkeypatch,
    capsys,
    dispatched_recurrence_id: str | None,
    run_recurrence_id: str | None,
    expected: str,
) -> None:
    """Every update in the Updates chat has the chat's name and id, so only the recurrence tells
    the dispatch that started this run from an earlier one; with no id on a side, the name does."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "Updates")
    monkeypatch.setenv("MINDS_CHAT_ID", "agent-updates-chat")
    if run_recurrence_id is not None:
        monkeypatch.setenv("MINDS_RECURRENCE_ID", run_recurrence_id)
    _write_updates_dispatch(tmp_path, dispatched_recurrence_id)

    root = ["--repo-root", str(tmp_path)]
    assert update_self.main(["run-status", "started-by", *root]) == 0
    assert capsys.readouterr().out.strip() == expected


def test_the_marker_mirrors_the_apply_into_the_run_record(
    tmp_path, monkeypatch
) -> None:
    """The app reads the apply's liveness from run.json alone, so every marker
    restamp lands there and clearing the marker clears it."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0

    _plant_marker(tmp_path, phase=update_apply_contract.PHASE_MERGED, updated_at=2000.0)
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.apply_phase == update_apply_contract.PHASE_MERGED
    assert status.apply_updated_at == 2000.0
    assert status.chat_agent_name == "update-lead"

    _plant_marker(tmp_path, phase=update_apply_contract.PHASE_BUILT, updated_at=2100.0)
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.apply_phase == update_apply_contract.PHASE_BUILT
    assert status.apply_updated_at == 2100.0

    update_apply_contract.clear_marker(tmp_path)
    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.apply_phase is None
    assert status.apply_updated_at is None


def test_a_landed_apply_records_when_it_landed_in_the_run_record(
    apply_repo: Path, monkeypatch
) -> None:
    """The app says the update is finishing, not preparing, between the landing and the verdict."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert (
        update_self.main(["run-status", "start", "--repo-root", str(apply_repo)]) == 0
    )
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    clock = _Clock()

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
        clock=clock,
    )

    assert code == 0
    status = update_apply_contract.read_run_status(apply_repo)
    assert status is not None
    assert status.apply_phase is None
    # Stamped on the apply's own clock, like every other fact of the landing.
    assert status.applied_at is not None and 1000.0 < status.applied_at <= clock.value


def test_a_rolled_back_apply_records_no_landing(apply_repo: Path, monkeypatch) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert (
        update_self.main(["run-status", "start", "--repo-root", str(apply_repo)]) == 0
    )
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)
    runner.respond(("npm", "run", "build"), _Result(returncode=1, stderr="boom"))

    code = _apply(
        runner,
        _FakeHttp(_all_healthy),
        _FakeSpawner(),
        apply_repo,
        target_ref="minds-v0.4.2",
    )

    assert code == 2
    status = update_apply_contract.read_run_status(apply_repo)
    assert status is not None
    assert status.apply_phase is None
    assert status.applied_at is None


def _record_delegated_run(repo_root: Path, monkeypatch) -> None:
    """Record a run whose lead, ``update-lead``, has handed the merge to the worker ``update-self``."""
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    root = ["--repo-root", str(repo_root)]
    assert update_self.main(["run-status", "start", *root]) == 0
    assert update_self.main(["run-status", "delegate", "update-self", *root]) == 0


def test_an_apply_stops_the_runs_worker_before_it_merges_or_boots_anything(
    apply_repo: Path, monkeypatch
) -> None:
    """The worker's idle session holds memory the pre-flight boots need, and its work is done."""
    _record_delegated_run(apply_repo, monkeypatch)
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner()
    seen_at_stop: list[tuple[bool, int]] = []

    def observe(argv: list[str]) -> None:
        if argv[:2] == ["mngr", "stop"]:
            seen_at_stop.append((runner.ran("git", "merge"), len(spawner.spawns)))

    runner.on_command = observe

    code = _apply(
        runner, _FakeHttp(_all_healthy), spawner, apply_repo, target_ref="minds-v0.4.2"
    )

    assert code == 0
    assert runner.argvs_starting("mngr", "stop") == [["mngr", "stop", "update-self"]]
    assert seen_at_stop == [(False, 0)]
    assert spawner.spawns, "the backend change should have been pre-flighted"


@pytest.mark.parametrize("has_run_record", [False, True])
def test_an_apply_with_no_worker_on_record_stops_nothing(
    apply_repo: Path, monkeypatch, has_run_record: bool
) -> None:
    # Without a run record (an apply run by hand) or with a run that never delegated, or whose
    # verdict already cleared the worker, there is nobody to stop.
    if has_run_record:
        _record_delegated_run(apply_repo, monkeypatch)
        root = ["--repo-root", str(apply_repo)]
        assert (
            update_self.main(["run-status", "verdict", "STUCK", "--detail", "x", *root])
            == 0
        )
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert runner.argvs_starting("mngr", "stop") == []


def test_another_chats_apply_leaves_a_running_updates_worker_alone(
    apply_repo: Path, monkeypatch
) -> None:
    """A critical-app pass lands through the same apply, maybe while the update's worker is mid-work."""
    _record_delegated_run(apply_repo, monkeypatch)
    monkeypatch.setenv("MNGR_AGENT_NAME", "critical-app-chat")
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert runner.argvs_starting("mngr", "stop") == []


@pytest.mark.parametrize(
    ("run_recurrence_id", "lead_recurrence_id", "is_worker_stopped"),
    [
        ("recurrence-agent-1", "recurrence-agent-2", False),
        ("recurrence-agent-1", "recurrence-agent-1", True),
        ("recurrence-agent-1", None, True),
        (None, "recurrence-agent-2", True),
    ],
)
def test_an_apply_stops_the_worker_only_of_its_leads_own_recurrence(
    apply_repo: Path,
    monkeypatch,
    run_recurrence_id: str | None,
    lead_recurrence_id: str | None,
    is_worker_stopped: bool,
) -> None:
    """Every update in the Updates chat has the same lead's name, so a later recurrence's apply
    must not stop the worker an earlier run's record names; with no id on a side, the name decides."""
    if run_recurrence_id is not None:
        monkeypatch.setenv("MINDS_RECURRENCE_ID", run_recurrence_id)
    _record_delegated_run(apply_repo, monkeypatch)
    monkeypatch.delenv("MINDS_RECURRENCE_ID", raising=False)
    if lead_recurrence_id is not None:
        monkeypatch.setenv("MINDS_RECURRENCE_ID", lead_recurrence_id)
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert runner.argvs_starting("mngr", "stop") == (
        [["mngr", "stop", "update-self"]] if is_worker_stopped else []
    )


@pytest.mark.parametrize(
    ("stop_outcome", "expected_warning"),
    [
        (
            _Result(returncode=1, stderr="no such agent"),
            "could not stop the update worker update-self: `mngr stop` exited 1: no such agent",
        ),
        (
            subprocess.TimeoutExpired(cmd="mngr stop update-self", timeout=120),
            "could not stop the update worker update-self (TimeoutExpired: ",
        ),
    ],
)
def test_an_apply_whose_worker_will_not_stop_lands_anyway(
    apply_repo: Path,
    monkeypatch,
    capsys,
    stop_outcome: object,
    expected_warning: str,
) -> None:
    _record_delegated_run(apply_repo, monkeypatch)
    runner = _apply_runner(_DOCS_DIFF, apply_repo)
    runner.respond(("mngr", "stop"), stop_outcome)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert expected_warning in capsys.readouterr().err


def test_run_status_start_clears_the_previous_runs_landing(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "update-lead")
    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0
    _plant_marker(tmp_path)
    update_apply_contract.clear_marker(tmp_path, landed_at=time.time())
    landed = update_apply_contract.read_run_status(tmp_path)
    assert landed is not None and landed.applied_at is not None

    assert update_self.main(["run-status", "start", "--repo-root", str(tmp_path)]) == 0

    status = update_apply_contract.read_run_status(tmp_path)
    assert status is not None
    assert status.applied_at is None


def test_the_marker_does_not_invent_a_run_record(tmp_path) -> None:
    # An apply run by hand outside a pass has no run to report to; a record
    # conjured here would name no chat and lock the app's row for good.
    _plant_marker(tmp_path)
    assert update_apply_contract.read_run_status(tmp_path) is None
    update_apply_contract.clear_marker(tmp_path)
    assert update_apply_contract.read_run_status(tmp_path) is None


def test_a_failed_preflight_rejects_the_merge_before_the_bundle_is_touched(
    apply_repo: Path,
) -> None:
    """A combined frontend+backend release whose backend cannot boot is
    rejected while the live bundle is still the one that was serving, rather
    than after the build has rewritten it."""
    runner = _apply_runner(_FRONTEND_DIFF + _BACKEND_DIFF, apply_repo)
    spawner = _FakeSpawner(output="Traceback: ImportError boom", exited=True)

    def only_live_healthy(url: str) -> int | None:
        return 200 if _is_live(url) else None

    code = _apply(runner, _FakeHttp(only_live_healthy), spawner, apply_repo)

    assert code == 2
    assert spawner.spawns == [_shell_preflight_argv(apply_repo)]
    assert not runner.ran("npm", "run", "build")
    assert not runner.ran(*_RESTART)
    assert _bundle_exists(apply_repo)


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        # rollback-last reverts the kept point as a merge, which a fast-forward never lands.
        pytest.param(
            ["--ff-only", "--keep-rollback-point"],
            "cannot be combined with --ff-only",
            id="fast-forward-cannot-keep-a-rollback-point",
        ),
        # The worker's ``update-self:`` merge is read along the first-parent line, and an
        # ordinary merge puts it on a second parent, so the landing would read as the
        # previous update's.
        pytest.param(
            ["--target-ref", "minds-v0.0.2"],
            "must fast-forward",
            id="update-self-landing-must-fast-forward",
        ),
        # Refused as the rollback point's problem, not --ff-only's: dropping --ff-only is
        # the one wrong fix.
        pytest.param(
            ["--ff-only", "--target-ref", "minds-v0.0.2", "--keep-rollback-point"],
            "with --ff-only and without --keep-rollback-point",
            id="update-self-landing-cannot-keep-a-rollback-point",
        ),
        # The rollback point records the pass's apps and services from its scope file.
        pytest.param(
            ["--keep-rollback-point"],
            "--keep-rollback-point and --pass-scope go together",
            id="a-rollback-point-needs-the-pass-scope",
        ),
    ],
)
def test_apply_refuses_a_flag_combination_it_cannot_honor(
    apply_repo: Path, flags: list[str], message: str
) -> None:
    with pytest.raises(SystemExit, match=message):
        update_self.main(
            ["apply", "--merge-ref", "HEAD", *flags, "--repo-root", str(apply_repo)]
        )
    assert update_apply_contract.read_marker(apply_repo) is None
    assert _rollback_point(apply_repo) is None


def _rollback_point(repo_root: Path) -> "update_apply_contract.LastGoodRecord | None":
    return update_apply_contract.read_last_good(repo_root)


def _apply_keeping_the_rollback_point(
    runner: _RecordingRunner,
    repo_root: Path,
    pass_scope: Sequence[update_apply.PassCreation] = (),
    worker_tree: Path | None = None,
) -> int:
    return update_apply.apply_update(
        _MERGE_REF,
        repo_root,
        ff_only=False,
        worker_tree=worker_tree,
        target_ref=None,
        runner=runner,
        http=_FakeHttp(_all_healthy),
        spawner=_FakeSpawner(),
        sleeper=_no_sleep,
        base_url=_LIVE_BASE,
        now=_Clock(),
        today=_TODAY,
        is_pid_live=lambda pid: False,
        expend=_tagging_expend,
        sweep_homes=(),
        keep_rollback_point=True,
        pass_scope=pass_scope,
    )


def test_an_apply_keeps_its_rollback_point_only_when_asked(apply_repo: Path) -> None:
    """The careful flow's apply leaves its copies and a record naming what it touched;
    an ordinary apply leaves neither, as before."""
    runner = _apply_runner(_FRONTEND_DIFF, apply_repo)

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.rollback_to == _ROLLBACK
    assert (
        record.merge_sha == _ROLLBACK
    )  # the fixture's HEAD answers the same sha before and after
    assert record.apps == ["system_interface"]
    assert record.programs == ["system_interface"]
    assert record.needs_system_services_restart is False
    assert {snapshot.name for snapshot in record.snapshots} == {
        bundle.snapshot_name for bundle in _LAYOUT.bundles
    }
    assert _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).exists()
    assert not _marker_exists(apply_repo)

    plain = _apply_runner(_FRONTEND_DIFF, apply_repo)
    assert _apply(plain, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0
    # The next apply, kept or not, replaces the point: the old record and copies are gone.
    assert _rollback_point(apply_repo) is None
    assert not _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).parent.exists()


def test_a_kept_rollback_point_is_offered_only_once_the_install_has_caught_up(
    apply_repo: Path, tmp_path: Path
) -> None:
    # The record is what lets a rollback start, and a rollback restoring node_modules
    # while `npm ci` rewrites them would leave a mixed tree, so the install catches up
    # with the moved lockfile before the record is written.
    npm_root = apply_repo / update_layout.NPM_ROOT_DIR
    _install_from_an_older_lockfile(npm_root / "node_modules")
    runner = _verifiable_runner(_FRONTEND_MANIFEST_DIFF, apply_repo)
    is_point_offered_during_install: list[bool] = []

    def install(argv: list[str]) -> None:
        if argv[:2] == ["npm", "ci"]:
            is_point_offered_during_install.append(
                _rollback_point(apply_repo) is not None
            )
            _finish_npm_install(npm_root / "node_modules", _LEFT_PAD | _QUERY_CORE)

    runner.on_command = install

    code = _apply_keeping_the_rollback_point(
        runner,
        apply_repo,
        worker_tree=_make_worker_tree(tmp_path, stamp=_FRONTEND_TREE_HASH),
    )

    assert code == 0
    assert is_point_offered_during_install == [False]
    assert _rollback_point(apply_repo) is not None


def test_the_record_names_every_critical_app_the_apply_touched(
    apply_repo: Path,
) -> None:
    """A shared-library change rebuilds every bundle, so each critical bundle owner is touched;
    a change under one app's directory touches that app; a non-critical app never counts by
    its paths alone: the pass scope is what names those."""
    _write_openable_app(apply_repo, "chat")
    _write_openable_app(apply_repo, "terminal")
    _write_openable_app(apply_repo, "roadmap", is_critical=False, program="roadmap-web")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL, "terminal": _TERMINAL_ROW_URL})
    runner = _apply_runner(
        "M\tsystem/libs/workspace_ui/src/origin.ts\nM\tsystem/apps/terminal/src/terminal_app/main.py\n"
        "M\tsystem/apps/roadmap/src/roadmap/main.py\n",
        apply_repo,
    )

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.apps == ["chat", "system_interface", "terminal"]
    assert record.programs == ["chat", "system_interface", "terminal"]


_RIDE_ALONG_DIFF = (
    _CHAT_FRONTEND_DIFF
    + "M\tsystem/apps/roadmap/src/roadmap/main.py\n"
    + "A\tsystem/apps/notes/app.toml\n"
    + "M\tsystem/services/host_backup/src/host_backup/runner.py\n"
    + "M\tsystem/services/oom_priority/bin/oom_tag_backstop.py\n"
    + "A\tsystem/services/share_gateway/pyproject.toml\n"
    + "M\t.agents/skills/digest/SKILL.md\n"
)


def _ride_along_pass_scope() -> list[update_apply.PassCreation]:
    """A careful pass over the chat and, riding along, an ordinary app, an app the merge adds,
    a service whose wiring names its programs, a service with none, a service the merge adds,
    and a skill."""
    return [
        update_apply.PassCreation("app", "chat", "system/apps/chat/", ("chat",)),
        update_apply.PassCreation(
            "app", "roadmap", "system/apps/roadmap/", ("roadmap-web",)
        ),
        update_apply.PassCreation("app", "notes", "system/apps/notes/", ("notes",)),
        update_apply.PassCreation(
            "service",
            "host_backup",
            "system/services/host_backup/",
            ("host-backup", "host-backup-sidecar"),
        ),
        update_apply.PassCreation(
            "service", "oom_priority", "system/services/oom_priority/", ()
        ),
        update_apply.PassCreation(
            "service",
            "share_gateway",
            "system/services/share_gateway/",
            ("share-gateway",),
        ),
        update_apply.PassCreation("skill", "digest", ".agents/skills/digest/", ()),
    ]


def test_the_record_takes_the_pass_scopes_other_apps_and_services(
    apply_repo: Path,
) -> None:
    """Beside the critical apps, the record takes the pass's other apps and services from
    its scope: the programs their wiring names, an added app named with nothing to restart,
    an added service with nothing to restart, and a service with no program left for the
    agent rather than escalated."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})

    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_RIDE_ALONG_DIFF, apply_repo),
            apply_repo,
            _ride_along_pass_scope(),
        )
        == 0
    )

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.apps == ["chat", "system_interface", "roadmap", "notes"]
    assert record.programs == [
        "chat",
        "host-backup",
        "host-backup-sidecar",
        "roadmap-web",
        "system_interface",
    ]
    assert record.unrestarted == ["oom_priority"]
    assert record.needs_system_services_restart is False


def test_a_rollback_restarts_the_pass_and_waits_on_critical_apps_alone(
    apply_repo: Path,
) -> None:
    """Only critical programs gate a rollback's verdict, as they gate the apply's: the pass's
    other programs are restarted, a creation with none is named for the agent, and the
    rollback still finishes rather than stopping for a services restart."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_RIDE_ALONG_DIFF, apply_repo),
            apply_repo,
            _ride_along_pass_scope(),
        )
        == 0
    )
    # The fixture's supervisor reports only the critical programs: the others never settle.
    runner = _rollback_runner(apply_repo)

    assert _rollback(runner, apply_repo) == 0

    assert runner.argvs_starting("supervisorctl", "restart") == [
        [
            "supervisorctl",
            "restart",
            "chat",
            "host-backup",
            "host-backup-sidecar",
            "roadmap-web",
            "system_interface",
        ]
    ]
    settled = _rollback_point(apply_repo)
    assert settled is not None
    assert settled.outcome == (
        "Rolled back to the previous version. oom_priority did not restart with it; "
        "ask your agent to restart them."
    )


# What ``app-manifest pass-scope`` writes for an app and a service (fields the reader does
# not use trimmed); system/libs/app_manifest's CLI test pins the same shape.
_PASS_SCOPE_FILE = """{
  "creations": [
    {
      "creation": {"type": "app", "name": "roadmap", "package": "roadmap", "manifest": "system/apps/roadmap/app.toml"},
      "primary": ["system/apps/roadmap/"],
      "wiring": [
        {"path": "system/supervisord.conf.d/roadmap.conf", "sections": ["program:roadmap", "program:roadmap-sync"]},
        {"path": "system/supervisord.conf.d/xvfb.conf", "sections": ["program:xvfb"]}
      ],
      "references": [], "context": [], "conventions": [], "exclude": [], "diff": null
    },
    {
      "creation": {"type": "service", "name": "oom_priority", "package": "oom_priority", "manifest": null},
      "primary": ["system/services/oom_priority/"],
      "wiring": [],
      "references": [], "context": [], "conventions": [], "exclude": [], "diff": null
    }
  ],
  "diff": null
}
"""


def test_the_pass_scope_reader_takes_each_creations_programs_from_its_wiring(
    tmp_path: Path,
) -> None:
    scope_file = tmp_path / "scope.json"
    scope_file.write_text(_PASS_SCOPE_FILE)

    assert update_apply.read_pass_scope(scope_file) == [
        update_apply.PassCreation(
            "app",
            "roadmap",
            "system/apps/roadmap/",
            ("roadmap", "roadmap-sync", "xvfb"),
        ),
        update_apply.PassCreation(
            "service", "oom_priority", "system/services/oom_priority/", ()
        ),
    ]


def test_the_pass_scope_reader_refuses_a_file_that_is_not_one(tmp_path: Path) -> None:
    scope_file = tmp_path / "scope.json"
    scope_file.write_text('{"creation": {"type": "app"}}')

    with pytest.raises(ValueError, match="is not a pass scope file"):
        update_apply.read_pass_scope(scope_file)


@pytest.mark.parametrize("diff", [_BACKEND_MANIFEST_DIFF, _APP_PYPROJECT_DIFF])
def test_the_record_names_every_critical_app_when_the_apply_resyncs_the_venv(
    apply_repo: Path, diff: str
) -> None:
    """A backend manifest or an app pyproject re-syncs the workspace venv every app runs
    from, and copies it aside first: a rollback that restores that copy has to restart
    every critical app, so the record names them all, not the shell alone."""
    _write_app(apply_repo, "chat", "chat", "chat-app", True)
    runner = _apply_runner(diff, apply_repo)

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.apps == ["chat", "system_interface"]
    assert record.programs == ["chat", "system_interface"]


@pytest.mark.parametrize(
    ("diff", "needs_restart"),
    [
        (_FRONTEND_DIFF, False),
        ("M\tsystem/scripts/bootstrap.sh\n", True),
        ("M\tsystem/libs/bootstrap/src/bootstrap/main.py\n", True),
        ("M\tsystem/Dockerfile\n", True),
        (_PROVISIONER_DIFF, True),
    ],
)
def test_a_diff_that_reaches_the_workspaces_own_setup_needs_the_services_agent_restarted(
    apply_repo: Path, diff: str, needs_restart: bool
) -> None:
    runner = _apply_runner(diff, apply_repo)

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.needs_system_services_restart is needs_restart


def _rollback_runner(repo_root: Path) -> _RecordingRunner:
    runner = _RecordingRunner(repo_root=repo_root)
    runner.respond(("git", "status", "--porcelain"), _Result(stdout=""))
    runner.respond(("git", "diff", "--cached", "--quiet"), _Result(returncode=1))
    runner.respond(
        ("git", "diff", "--name-only"),
        _Result(stdout=_CHAT_FRONTEND_DIFF.split("\t")[1]),
    )
    runner.respond(("supervisorctl", "status"), _supervisor_status(5151))
    return runner


def _rollback(
    runner: _RecordingRunner, repo_root: Path, http: _FakeHttp | None = None
) -> int:
    return update_apply.rollback_last(
        repo_root,
        runner=runner,
        http=http if http is not None else _FakeHttp(_all_healthy),
        sleeper=_no_sleep,
        base_url=_LIVE_BASE,
        now=_Clock(),
        is_pid_live=lambda pid: False,
    )


def test_rolling_back_restores_the_copies_and_restarts_exactly_the_recorded_programs(
    apply_repo: Path,
) -> None:
    """A rollback from the notice is the apply's forward revert plus the copies put back,
    restarting only what the apply touched -- never the services agent."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    # A chat frontend change: one ``npm run build`` rebuilds every bundle, so the
    # shell is touched as a bundle owner even though none of its files changed.
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.programs == ["chat", "system_interface"]
    # The apply's copies are the bundles; scribble on the live one so the restore is visible.
    live_index = apply_repo / _CHAT_PAGE
    kept_index = _snapshot_copy(apply_repo, _CHAT_BUNDLE.snapshot_name) / "index.html"
    kept_text = kept_index.read_text()
    live_index.write_text("<!doctype html>the update's build")
    runner = _rollback_runner(apply_repo)
    http = _FakeHttp(_all_healthy)

    code = _rollback(runner, apply_repo, http)

    assert code == 0
    assert runner.ran("git", "revert", "-m", "1", "--no-commit", record.merge_sha)
    commit = next(call for call in runner.calls if call[:2] == ["git", "commit"])
    assert commit[-1].startswith(update_apply._ROLLBACK_SUBJECT_PREFIX)
    assert runner.argvs_starting("supervisorctl", "restart") == [
        ["supervisorctl", "restart", "chat", "system_interface"]
    ]
    assert not runner.ran(*_RESTART)
    assert live_index.read_text() == kept_text
    assert _health_url(_CHAT_ROW_URL) in http.page_urls
    assert _refreshed_the_view(runner, apply_repo)
    settled = _rollback_point(apply_repo)
    assert settled is not None
    assert settled.outcome == "Rolled back to the previous version."
    assert settled.progress is None
    assert not _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).parent.exists()
    # A second rollback of a settled point is refused; confirming closes it.
    assert _rollback(_rollback_runner(apply_repo), apply_repo) == 1
    assert update_apply.confirm_last(apply_repo) == 0
    assert _rollback_point(apply_repo) is None


def test_rolling_back_removes_what_the_update_generated_that_the_previous_version_does_not(
    apply_repo: Path,
) -> None:
    """The revert takes back the update's tracked files, but not the getting_started
    bundle its build wrote nor the mngr assets its refresh fetched. A previous version
    with neither the app nor the fetch script tracks or ignores neither, so left
    standing they keep the tree dirty and refuse the next apply."""
    getting_started = next(
        bundle for bundle in _LAYOUT.bundles if bundle.app == "getting_started"
    )
    script = apply_repo / update_layout.MNGR_ASSETS_SCRIPT
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("")
    assets = apply_repo / update_layout.MNGR_ASSETS_DIR
    apply_runner = _apply_runner(_FRONTEND_DIFF + _BACKEND_MANIFEST_DIFF, apply_repo)

    def fetch(argv: list[str]) -> None:
        if argv == ["bash", str(script)]:
            (assets / "apps").mkdir(parents=True, exist_ok=True)

    apply_runner.on_command = fetch
    assert _apply_keeping_the_rollback_point(apply_runner, apply_repo) == 0
    assert (
        assets.exists()
        and (apply_repo / getting_started.static_dir / "index.html").exists()
    )
    runner = _rollback_runner(apply_repo)

    def revert(argv: list[str]) -> None:
        if argv[:2] == ["git", "revert"]:
            script.unlink()
            (apply_repo / getting_started.frontend_dir / "package.json").unlink()

    runner.on_command = revert

    assert _rollback(runner, apply_repo) == 0

    assert not assets.exists()
    assert not (apply_repo / getting_started.static_dir).exists()
    assert (apply_repo / _SHELL_PAGE).exists()


@pytest.mark.parametrize(
    "diff",
    [_CHAT_FRONTEND_DIFF, _CHAT_FRONTEND_DIFF + "M\tsystem/scripts/bootstrap.sh\n"],
)
def test_a_failed_snapshot_restore_keeps_recovery_copies_even_when_health_would_pass(
    apply_repo: Path, diff: str
) -> None:
    assert (
        _apply_keeping_the_rollback_point(_apply_runner(diff, apply_repo), apply_repo)
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    failed_copy = record.snapshots[0]
    # A real filesystem failure: the destination stopped being a directory.
    # The kept copy is intact and still available for manual repair.
    shutil.rmtree(failed_copy.source)
    Path(failed_copy.source).write_text("obstructed recovery destination")
    runner = _rollback_runner(apply_repo)

    assert _rollback(runner, apply_repo, _FakeHttp(_all_healthy)) == 3

    settled = _rollback_point(apply_repo)
    assert settled is not None and settled.outcome is not None
    assert f"could not restore: {failed_copy.name}" in settled.outcome
    assert "copies are still kept" in settled.outcome
    assert settled.progress is None
    assert update_apply_contract.emergency_path(apply_repo).exists()
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    assert not runner.ran("supervisorctl", "restart")
    assert not runner.ran(*_RESTART)
    assert not _refreshed_the_view(runner, apply_repo)
    assert _rollback(_rollback_runner(apply_repo), apply_repo) == 1
    assert update_apply.confirm_last(apply_repo) == 0
    assert _rollback_point(apply_repo) is None
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    assert update_apply_contract.emergency_path(apply_repo).exists()


def test_a_rollback_that_needs_the_services_agent_restores_the_files_and_says_the_workspace_needs_a_restart(
    apply_repo: Path,
) -> None:
    """The outcome says the workspace needs a restart, in words rather than the command
    (the notice shows that behind "See details"), and names a pass creation with no
    program to restart, which the services restart does not reach either."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner("M\tsystem/scripts/bootstrap.sh\n", apply_repo),
            apply_repo,
            [
                update_apply.PassCreation(
                    "service", "oom_priority", "system/services/oom_priority/", ()
                )
            ],
        )
        == 0
    )
    runner = _rollback_runner(apply_repo)

    code = _rollback(runner, apply_repo)

    assert code == 0
    assert runner.ran("git", "revert")
    assert not runner.ran("supervisorctl", "restart")
    assert not runner.ran(*_RESTART)
    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.outcome is not None
    assert record.outcome.startswith(update_apply.SERVICES_RESTART_OUTCOME)
    assert "oom_priority did not restart with it" in record.outcome
    assert update_apply.SERVICES_RESTART_COMMAND not in record.outcome


def test_a_rollback_whose_workspace_does_not_settle_records_an_emergency(
    apply_repo: Path,
) -> None:
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_BACKEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    runner = _rollback_runner(apply_repo)

    code = _rollback(runner, apply_repo, _FakeHttp(lambda url: 503))

    assert code == 3
    assert update_apply_contract.emergency_path(apply_repo).exists()
    record = _rollback_point(apply_repo)
    assert record is not None and record.outcome is not None
    assert "did not come back healthy" in record.outcome


@pytest.mark.parametrize(
    "supervisord_path",
    [
        update_layout.SUPERVISORD_CONF,
        f"{update_layout.SUPERVISORD_DROPIN_DIR}chat.conf",
    ],
)
def test_rolling_back_reloads_the_supervisord_table_when_the_update_changed_it(
    apply_repo: Path, supervisord_path: str
) -> None:
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_BACKEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    runner = _rollback_runner(apply_repo)
    runner.respond(
        ("git", "diff", "--name-only"),
        _Result(
            stdout=f"{supervisord_path}\nsystem/apps/system_interface/imbue/system_interface/server.py\n"
        ),
    )

    assert _rollback(runner, apply_repo) == 0

    assert runner.ran("supervisorctl", "reread")
    assert runner.ran("supervisorctl", "update")


def test_a_rollback_that_dies_partway_settles_the_notice_and_keeps_the_copies(
    apply_repo: Path,
) -> None:
    """A record left mid-rollback is one the shell refuses every verb on, so a rollback
    that fails in a way nobody predicted has to settle it on the way out.

    The copies stay: the tree is half-restored at that point, and they are what an agent
    finishes the job by hand from.
    """
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    runner = _rollback_runner(apply_repo)
    runner.respond(
        ("git", "commit"),
        subprocess.CalledProcessError(1, ["git", "commit"], stderr="index locked"),
    )

    with pytest.raises(subprocess.CalledProcessError):
        _rollback(runner, apply_repo)

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.progress is None, "the notice would refuse both verbs forever"
    assert record.outcome is not None and "stopped partway through" in record.outcome
    assert "CalledProcessError" in record.outcome
    assert record.snapshots and all(
        Path(snapshot.copy).exists() for snapshot in record.snapshots
    )


def test_a_rollback_whose_revert_conflicts_aborts_it_and_keeps_the_copies(
    apply_repo: Path,
) -> None:
    """Work committed since the update can make the forward revert conflict. Nothing has
    changed at that point, so the revert is aborted and the record settled with git's
    reason; the copies stay, since the agent the outcome sends the user to finishes the
    revert by hand and restores the previous version from them."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    runner = _rollback_runner(apply_repo)
    runner.respond(
        ("git", "revert", "-m"),
        _Result(returncode=1, stderr="CONFLICT (content): Merge conflict in chat.html"),
    )

    assert _rollback(runner, apply_repo) == 1

    assert runner.ran("git", "revert", "--abort")
    assert not runner.ran("git", "commit")
    assert not runner.ran("supervisorctl", "restart")
    assert not _refreshed_the_view(runner, apply_repo)
    settled = _rollback_point(apply_repo)
    assert settled is not None and settled.progress is None
    assert settled.outcome is not None
    assert "could not be reverted" in settled.outcome
    assert "Merge conflict in chat.html" in settled.outcome
    assert "copies are still kept" in settled.outcome
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    # Settled, the point is refused a second rollback; Close drops the record and leaves the copies.
    assert _rollback(_rollback_runner(apply_repo), apply_repo) == 1
    assert update_apply.confirm_last(apply_repo) == 0
    assert _rollback_point(apply_repo) is None
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)


@pytest.mark.parametrize("is_other_rollback_running", [True, False])
def test_a_second_rollback_refuses_without_touching_the_record_or_the_copies(
    apply_repo: Path, is_other_rollback_running: bool
) -> None:
    """A rollback-last run by hand can land beside the one the shell launched; and a
    rollback killed outright leaves its progress behind unsettled. Either way another
    run must refuse before it reverts anything: it would settle the record over the
    first run's, or revert the revert the first run (or an agent) already committed."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None
    if not is_other_rollback_running:
        record.progress = update_apply._ROLLBACK_PROGRESS_RESTORING
        update_apply_contract.write_last_good(record, apply_repo)
    record_text = update_apply_contract.last_good_path(apply_repo).read_text()
    runner = _rollback_runner(apply_repo)
    lock_path = update_apply_contract.rollback_lock_path(apply_repo)

    with open(lock_path, "w") as lock_file:
        if is_other_rollback_running:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = _rollback(runner, apply_repo)

    assert code == 1
    assert not runner.ran("git", "revert")
    assert update_apply_contract.last_good_path(apply_repo).read_text() == record_text
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)


def test_confirm_refuses_while_a_rollback_holds_the_lock(apply_repo: Path) -> None:
    """A confirm landing after a just-launched rollback read the record, but before it wrote
    its progress, would discard the copies that rollback is about to restore from."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    record_text = update_apply_contract.last_good_path(apply_repo).read_text()

    with open(update_apply_contract.rollback_lock_path(apply_repo), "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = update_apply.confirm_last(apply_repo)

    assert code == 1
    assert update_apply_contract.last_good_path(apply_repo).read_text() == record_text
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    assert update_apply.confirm_last(apply_repo) == 0
    assert _rollback_point(apply_repo) is None


def test_closing_the_notice_of_a_failed_rollback_keeps_the_copies_it_kept(
    apply_repo: Path,
) -> None:
    """A rollback that could not restore health settles the notice with an outcome saying the
    copies are still kept for an agent, and the emergency record names where. The one verb
    the settled notice offers is Close, which runs confirm-last: it closes the record and
    leaves the copies exactly where that outcome points."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    assert (
        _rollback(_rollback_runner(apply_repo), apply_repo, _FakeHttp(lambda url: 503))
        == 3
    )

    assert update_apply.confirm_last(apply_repo) == 0

    assert _rollback_point(apply_repo) is None
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    assert update_apply_contract.emergency_path(apply_repo).exists()


def test_an_apply_refuses_to_replace_a_point_a_rollback_is_restoring_from(
    apply_repo: Path,
) -> None:
    """A fresh apply replaces the kept point by discarding its copies, which a running
    rollback-last is restoring from; it refuses rather than pulling them out from under it."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    record_text = update_apply_contract.last_good_path(apply_repo).read_text()

    with open(update_apply_contract.rollback_lock_path(apply_repo), "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = _apply(
            _apply_runner(_FRONTEND_DIFF, apply_repo),
            _FakeHttp(_all_healthy),
            _FakeSpawner(),
            apply_repo,
        )

    assert code == 1
    assert not _marker_exists(apply_repo)
    assert update_apply_contract.last_good_path(apply_repo).read_text() == record_text
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)


def test_rollback_and_confirm_without_a_kept_point_change_nothing(
    apply_repo: Path,
) -> None:
    runner = _rollback_runner(apply_repo)
    assert _rollback(runner, apply_repo) == 1
    assert not runner.ran("git", "revert")
    assert update_apply.confirm_last(apply_repo) == 0


def test_a_settled_verdict_needs_a_streak_on_unchanging_pids_across_every_program(
    apply_repo: Path,
) -> None:
    """The verdict resets on a pid change and passes only once every program held its pid
    through the streak; a program supervisord does not report RUNNING never settles."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    apps = update_probes.read_critical_apps(apply_repo)
    programs = ["system_interface", "chat"]

    def settle(status_answers: list[_Result], attempts: int) -> str | None:
        runner = _RecordingRunner(repo_root=apply_repo)
        runner.respond(("supervisorctl", "status"), status_answers)
        return update_probes.wait_settled(
            _FakeHttp(_all_healthy),
            apply_repo,
            runner,
            _no_sleep,
            shell_url=f"{_LIVE_BASE}{update_probes.HEALTH_PATH}",
            programs=programs,
            app_names=apps,
            require_stable_pid=True,
            attempts=attempts,
        )

    assert (
        settle([_supervisor_status(1)], attempts=update_probes.SETTLED_HEALTHY_PROBES)
        is None
    )

    # The chat turning over on the second probe restarts the streak: three more are needed.
    # (The canned list is consumed as it is answered, so each call gets a fresh one.)
    def turning() -> list[_Result]:
        mixed = (
            _supervisor_status(1, ["system_interface"]).stdout
            + _supervisor_status(2, ["chat"]).stdout
        )
        return [_supervisor_status(1), _Result(stdout=mixed), _supervisor_status(2)]

    assert settle(turning(), attempts=update_probes.SETTLED_HEALTHY_PROBES + 2) is None
    assert (
        settle(turning(), attempts=update_probes.SETTLED_HEALTHY_PROBES + 1) is not None
    )
    # A program that is not RUNNING is named.
    finding = settle([_supervisor_status(1, ["system_interface"])], attempts=2)
    assert finding is not None and "chat" in finding


def test_a_green_verdict_requires_the_service_to_stop_turning_over(
    apply_repo: Path,
) -> None:
    """A single 200 can land in the gap between two restarts of a settling stack.

    The apply once printed "confirmed healthy" on exactly that, and seconds later
    the live UI did not answer and supervisord had a new pid. The verdict arms the
    automatic rollback, so it has to describe settled state.
    """
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    # A different pid on every status call for the apply's entire budget, so no
    # run of consecutive probes ever shares one. The canned list's last entry
    # repeats once exhausted, which is the stack finally settling -- so the
    # rollback that follows can confirm the UI and this stays an ordinary exit 2.
    runner.respond(
        ("supervisorctl", "status"),
        [
            _supervisor_status(7000 + offset)
            for offset in range(update_probes.HEALTH_ATTEMPTS + 1)
        ],
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 2, "a stack that is still restarting is not a healthy apply"
    assert len(runner.argvs_starting(*_RESTART)) == 2  # forward, then recovery


def test_a_settled_verdict_tolerates_a_pid_that_settles_partway_through(
    apply_repo: Path,
) -> None:
    """The confirmation restarts on a pid change rather than failing on one: a restart
    landing mid-confirmation is exactly the normal case this budget exists for."""
    runner = _apply_runner(_BACKEND_DIFF, apply_repo)
    runner.respond(
        ("supervisorctl", "status"),
        [_supervisor_status(7001), _supervisor_status(7002)],
    )

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0


def test_main_routes_rollback_last_and_confirm_last(apply_repo: Path) -> None:
    assert update_self.main(["confirm-last", "--repo-root", str(apply_repo)]) == 0
    assert update_self.main(["rollback-last", "--repo-root", str(apply_repo)]) == 1


@pytest.mark.parametrize("diff", [_CHAT_FRONTEND_DIFF, _FRONTEND_DIFF])
def test_a_frontend_apply_keeps_both_bundle_owners_in_its_rollback(
    apply_repo: Path,
    diff: str,
) -> None:
    """Either frontend edit replaces every bundle. Include both critical owners even when a
    source stamp is unchanged, and restart both when their copies are restored."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    # The pre-apply bundle carries the stamp the emulated build will write again.
    _write_bundle(apply_repo, stamp="same-source")
    runner = _apply_runner(diff, apply_repo)
    runner.build_stamp = "same-source"

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    record = _rollback_point(apply_repo)
    assert record is not None
    assert record.apps == ["chat", "system_interface"]
    assert record.programs == ["chat", "system_interface"]
    rollback_runner = _rollback_runner(apply_repo)
    assert _rollback(rollback_runner, apply_repo) == 0
    assert rollback_runner.argvs_starting("supervisorctl", "restart") == [
        ["supervisorctl", "restart", "chat", "system_interface"]
    ]


def test_a_merge_that_changed_nothing_keeps_no_rollback_point(apply_repo: Path) -> None:
    """``rollback_to`` is HEAD for such a merge, so a kept point would offer to revert
    whatever merge HEAD already was."""
    runner = _apply_runner("", apply_repo)

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    assert _rollback_point(apply_repo) is None
    assert not _snapshot_copy(apply_repo, _SHELL_BUNDLE.snapshot_name).parent.exists()


def test_a_rollback_with_no_program_to_restart_skips_the_restart(
    apply_repo: Path,
) -> None:
    """A supervisord drop-in alone touches no program's code or bundle; supervisorctl
    refuses a bare ``restart``, and there is nothing to hold a pid steady for."""
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner("M\tsystem/supervisord.conf.d/chat.conf\n", apply_repo),
            apply_repo,
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.programs == [] and record.apps == []
    runner = _rollback_runner(apply_repo)
    runner.respond(
        ("git", "diff", "--name-only"),
        _Result(stdout="system/supervisord.conf.d/chat.conf\n"),
    )

    assert _rollback(runner, apply_repo) == 0

    assert runner.ran("supervisorctl", "reread")
    assert not runner.ran("supervisorctl", "restart")
    settled = _rollback_point(apply_repo)
    assert (
        settled is not None
        and settled.outcome == "Rolled back to the previous version."
    )


def _unbuilt_health_page(url: str) -> update_runtime.FetchedPage | None:
    """The chat's health route as it answers over a missing bundle: 200, and its own word that it
    serves the placeholder. Every other page is the built app's."""
    if url.endswith(update_probes.HEALTH_PATH) and url.startswith(_CHAT_ROW_URL):
        return update_runtime.FetchedPage(
            status=200,
            body='{"status": "ok", "is_frontend_built": false}',
            headers={"content-type": "application/json"},
        )
    return _built_app_page(url)


def test_a_rollback_whose_restored_app_serves_no_page_is_an_emergency_that_keeps_the_copies(
    apply_repo: Path,
) -> None:
    """The health route answers over a missing bundle, so a restored copy that restored no
    page would otherwise read as a rollback that worked, and the copies would be discarded
    on that word. The app's own health route says whether its page is there."""
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    record = _rollback_point(apply_repo)
    assert record is not None and record.snapshots
    runner = _rollback_runner(apply_repo)

    code = _rollback(
        runner,
        apply_repo,
        _FakeHttp(_all_healthy, page_responder=_unbuilt_health_page),
    )

    assert code == 3
    assert update_apply_contract.emergency_path(apply_repo).exists()
    settled = _rollback_point(apply_repo)
    assert settled is not None and settled.outcome is not None
    assert "is_frontend_built: false" in settled.outcome
    assert "copies are still kept" in settled.outcome
    assert all(Path(snapshot.copy).exists() for snapshot in record.snapshots)
    assert not _refreshed_the_view(runner, apply_repo)


# agent_restart_verdict

_SETUP_BEFORE = ': "${TTYD_VERSION:=1.7.7}"\n: "${CLAUDE_CODE_VERSION:=2.1.269}"\n: "${PI_VERSION:=0.87.1}"\n'
_SETTINGS_BEFORE = '[agent_types.claude]\nparent_type = "claude"\nversion = "2.1.269"\n\n[agent_types.chat]\nparent_type = "claude"\n'
_AGY_INSTALLER_BEFORE = '#!/usr/bin/env bash\nAGY_VERSION="1.4.3"\n'
_PINS_BEFORE = update_classification.HarnessPinFiles(
    setup_system=_SETUP_BEFORE,
    mngr_settings=_SETTINGS_BEFORE,
    agy_installer=_AGY_INSTALLER_BEFORE,
)


@pytest.mark.parametrize(
    "changed_paths, pins_after, expected_triggers",
    [
        (
            ["system/scripts/setup_system.sh", ".mngr/settings.toml"],
            _PINS_BEFORE._replace(
                setup_system=_SETUP_BEFORE.replace("2.1.269", "2.1.280"),
                mngr_settings=_SETTINGS_BEFORE.replace("2.1.269", "2.1.280"),
            ),
            (
                "CLAUDE_CODE_VERSION: 2.1.269 -> 2.1.280",
                "agent_types.claude.version: 2.1.269 -> 2.1.280",
            ),
        ),
        (
            ["system/scripts/agy_install.sh"],
            _PINS_BEFORE._replace(
                agy_installer=_AGY_INSTALLER_BEFORE.replace("1.4.3", "1.4.7")
            ),
            ("AGY_VERSION: 1.4.3 -> 1.4.7",),
        ),
        (
            [".pi/extensions/policy_guards.ts", ".pi/extensions/pi_extensions_test.py"],
            _PINS_BEFORE,
            ("harness extension: .pi/extensions/policy_guards.ts",),
        ),
        # A pin that is not a harness's, hook scripts run fresh on every call, and an installer
        # edit that keeps its pin installs the same binary.
        (
            [
                "system/scripts/setup_system.sh",
                "system/scripts/agent_block_pipe_tail_head.sh",
                "system/scripts/agy_install.sh",
            ],
            _PINS_BEFORE._replace(
                setup_system=_SETUP_BEFORE.replace("1.7.7", "1.7.8"),
                agy_installer=_AGY_INSTALLER_BEFORE + "# a comment\n",
            ),
            (),
        ),
    ],
    ids=["claude-bump", "agy-bump", "pi-extension", "unrelated"],
)
def test_agent_restart_verdict_names_what_a_running_harness_would_miss(
    changed_paths: list[str],
    pins_after: update_classification.HarnessPinFiles,
    expected_triggers: tuple[str, ...],
) -> None:
    verdict = update_classification.agent_restart_verdict(
        changed_paths, _PINS_BEFORE, pins_after
    )

    assert verdict.triggers == expected_triggers
    assert verdict.is_needed is bool(expected_triggers)


def test_agent_restart_verdict_cli_reads_both_trees_from_git(tmp_path, capsys) -> None:
    # The settings file is absent from the tree the agents started from, so its pin reads as
    # unset; that tree still names its Antigravity installer by version, as before its rename.
    def _write(rel: str, text: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    _git_in(tmp_path, "init", "-q")
    _git_in(tmp_path, "config", "user.email", "test@example.com")
    _git_in(tmp_path, "config", "user.name", "test")
    _write(update_layout.PROVISIONER_SCRIPT, _SETUP_BEFORE)
    _write("system/scripts/agy_install-1.4.3.sh", _AGY_INSTALLER_BEFORE)
    _git_in(tmp_path, "add", "-A")
    _git_in(tmp_path, "commit", "-q", "-m", "before")
    _git_in(
        tmp_path,
        "mv",
        "system/scripts/agy_install-1.4.3.sh",
        "system/scripts/agy_install.sh",
    )
    _write(
        "system/scripts/agy_install.sh",
        _AGY_INSTALLER_BEFORE.replace("1.4.3", "1.4.7"),
    )
    _write(
        update_layout.PROVISIONER_SCRIPT,
        _SETUP_BEFORE.replace("2.1.269", "2.1.280"),
    )
    _write(update_classification.MNGR_SETTINGS_PATH, _SETTINGS_BEFORE)
    _write(".pi/extensions/policy_guards.ts", "export default () => {};\n")
    _git_in(tmp_path, "add", "-A")
    _git_in(tmp_path, "commit", "-q", "-m", "after")

    code = update_self.main(
        [
            "agent-restart-verdict",
            "--before",
            "HEAD^1",
            "--after",
            "HEAD",
            "--repo-root",
            str(tmp_path),
        ]
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out) == {
        "needed": True,
        "triggers": [
            "AGY_VERSION: 1.4.3 -> 1.4.7",
            "CLAUDE_CODE_VERSION: 2.1.269 -> 2.1.280",
            "agent_types.claude.version: unset -> 2.1.269",
            "harness extension: .pi/extensions/policy_guards.ts",
        ],
    }


# The root venv's fresh-target swap


def _venvs_root(repo_root: Path) -> Path:
    return venv_links.venvs_root(_uv_cache_dir(repo_root))


def _link_live_venv(repo_root: Path) -> Path:
    """The venv a live workspace runs: ``.venv`` linked to a synced target."""
    root = _venvs_root(repo_root)
    target = venv_links.target_for(root, repo_root)
    venv_links.write_owner(target, repo_root / ".venv")
    (target / "bin").mkdir(parents=True)
    (target / "bin" / "marker.txt").write_text("pre-apply venv")
    venv_links.switch_link(repo_root, target)
    return target


def _venv_target(repo_root: Path) -> Path:
    return Path(os.path.realpath(repo_root / ".venv"))


def _fresh_venv_sync(runner: _RecordingRunner) -> tuple[list[str], dict]:
    syncs = [
        (argv, env)
        for argv, env in zip(runner.calls, runner.envs)
        if argv[:2] == ["uv", "sync"]
        and env is not None
        and "UV_PROJECT_ENVIRONMENT" in env
    ]
    assert len(syncs) == 1, syncs
    argv, env = syncs[0]
    assert env is not None
    return argv, env


class _RestartWatch:
    """Records the venv ``.venv`` resolves to at each restart, and which pre-apply
    target still exists then; ``unhealthy_restarts`` makes the first N restarts fail
    their health checks."""

    def __init__(
        self, repo_root: Path, previous: Path | None, unhealthy_restarts: int = 0
    ):
        self.repo_root = repo_root
        self.previous = previous
        self.unhealthy_restarts = unhealthy_restarts
        self.restarts = 0
        self.venv_at_restart: list[Path] = []
        self.previous_exists_at_restart: list[bool] = []

    def __call__(self, argv: list[str]) -> None:
        if argv[:3] == ["mngr", "start", "--restart"]:
            self.restarts += 1
            self.venv_at_restart.append(_venv_target(self.repo_root))
            self.previous_exists_at_restart.append(
                self.previous is not None and self.previous.is_dir()
            )

    def health(self, url: str) -> int:
        return 500 if 0 < self.restarts <= self.unhealthy_restarts else 200


def test_a_manifest_apply_syncs_a_fresh_target_preflights_it_and_swaps_it_in(
    apply_repo: Path,
) -> None:
    previous = _link_live_venv(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    watch = _RestartWatch(apply_repo, previous)
    runner.on_command = watch
    spawner = _FakeSpawner()

    assert _apply(runner, _FakeHttp(watch.health), spawner, apply_repo) == 0

    argv, env = _fresh_venv_sync(runner)
    new = Path(env["UV_PROJECT_ENVIRONMENT"])
    assert argv == ["uv", "sync", "--all-packages", "--frozen"]
    # Its real path, beside the uv cache, so the scripts' #! lines name it.
    assert new.parent == _venvs_root(apply_repo) and new != previous
    assert str(new) == os.path.realpath(new)
    # The pre-flight boots the shell from the new target, not from the live venv.
    assert spawner.spawns[0][0] == str(
        new / "bin" / Path(update_layout.SYSTEM_INTERFACE_EXECUTABLE).name
    )
    # The link moved before the restart, and the old target lived through it.
    assert watch.venv_at_restart == [Path(os.path.realpath(new))]
    assert watch.previous_exists_at_restart == [True]
    # A healthy restart leaves only the new one.
    assert _venv_target(apply_repo) == Path(os.path.realpath(new))
    assert not previous.exists()
    assert venv_links.read_owner(new) == venv_links.Owner(
        link=str(apply_repo / ".venv"), holder_pid=None
    )
    assert update_apply_contract.read_marker(apply_repo) is None


def test_a_rolled_back_manifest_apply_switches_the_venv_back(apply_repo: Path) -> None:
    previous = _link_live_venv(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    watch = _RestartWatch(apply_repo, previous, unhealthy_restarts=1)
    runner.on_command = watch

    assert _apply(runner, _FakeHttp(watch.health), _FakeSpawner(), apply_repo) == 2

    _, env = _fresh_venv_sync(runner)
    new = Path(env["UV_PROJECT_ENVIRONMENT"])
    # The forward restart ran on the new venv, the recovery's on the old one.
    assert watch.venv_at_restart == [Path(os.path.realpath(new)), previous.resolve()]
    assert _venv_target(apply_repo) == previous.resolve()
    assert (previous / "bin" / "marker.txt").read_text() == "pre-apply venv"
    assert not new.exists() and not venv_links.owner_path(new).exists()


def test_a_preflight_failure_drops_the_fresh_target_and_never_moves_the_link(
    apply_repo: Path,
) -> None:
    previous = _link_live_venv(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    spawner = _FakeSpawner(output="ImportError: no module named broken", exited=True)

    # Only the live workspace answers; the pre-flight boot never does.
    http = _FakeHttp(lambda url: 200 if _is_live(url) else None)
    assert _apply(runner, http, spawner, apply_repo) == 2

    assert _venv_target(apply_repo) == previous.resolve()
    assert sorted(path.name for path in _venvs_root(apply_repo).iterdir()) == [
        previous.name,
        venv_links.owner_path(previous).name,
    ]
    assert runner.argvs_starting("mngr", "start", "--restart") == []


def test_the_first_manifest_apply_converts_a_real_venv_into_a_link(
    apply_repo: Path,
) -> None:
    (apply_repo / ".venv" / "bin").mkdir(parents=True)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    aside = apply_repo / update_environment.VENV_ASIDE_NAME
    aside_at_restart: list[bool] = []

    def watch(argv: list[str]) -> None:
        if argv[:3] == ["mngr", "start", "--restart"]:
            aside_at_restart.append(aside.is_dir())

    runner.on_command = watch

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    _, env = _fresh_venv_sync(runner)
    assert (apply_repo / ".venv").is_symlink()
    assert _venv_target(apply_repo) == Path(
        os.path.realpath(env["UV_PROJECT_ENVIRONMENT"])
    )
    # The real directory waited aside through the restart, and is gone once it was healthy.
    assert aside_at_restart == [True]
    assert not aside.exists()


def test_a_rolled_back_first_apply_puts_the_real_venv_back(apply_repo: Path) -> None:
    (apply_repo / ".venv").mkdir()
    (apply_repo / ".venv" / "marker.txt").write_text("real venv")
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    watch = _RestartWatch(apply_repo, None, unhealthy_restarts=1)
    runner.on_command = watch

    assert _apply(runner, _FakeHttp(watch.health), _FakeSpawner(), apply_repo) == 2

    venv = apply_repo / ".venv"
    assert not venv.is_symlink()
    assert (venv / "marker.txt").read_text() == "real venv"
    assert not (apply_repo / update_environment.VENV_ASIDE_NAME).exists()
    assert [path for path in _venvs_root(apply_repo).iterdir()] == []


def test_a_resumed_apply_reuses_its_fresh_target(apply_repo: Path) -> None:
    previous = _link_live_venv(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    first = update_environment.begin_venv_swap(apply_repo, runner, None)

    again = update_environment.begin_venv_swap(apply_repo, runner, first)

    assert again == first
    assert first.previous == os.path.realpath(previous)
    assert venv_links.read_owner(Path(first.new)) == venv_links.Owner(
        link=str(apply_repo / ".venv"), holder_pid=os.getpid()
    )
    assert venv_links.read_owner(previous) == venv_links.Owner(
        link=str(apply_repo / ".venv"), holder_pid=os.getpid()
    )


def test_an_interrupted_swap_is_switched_back_by_boot_recovery(
    apply_repo: Path,
) -> None:
    previous = _link_live_venv(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    swap = update_environment.begin_venv_swap(apply_repo, runner, None)
    update_environment.switch_venv(apply_repo, swap)
    marker = update_apply_contract.ApplyMarker(
        dri_agent="lead",
        rollback_to=_ROLLBACK,
        merge_ref=_MERGE_REF,
        target_ref=None,
        ff_only=True,
        worker_tree=None,
        phase=update_apply_contract.PHASE_SNAPSHOTTED,
        pid=999_999,
        started_at=1.0,
        updated_at=1.0,
        live_service_restarted=True,
        venv_swap=swap,
    )
    update_apply_contract.write_marker(marker, apply_repo, lambda: 1.0)
    assert update_apply_contract.read_marker(apply_repo) == marker

    assert _recover(runner, _FakeHttp(_all_healthy), apply_repo, no_restart=True) == 0

    assert _venv_target(apply_repo) == previous.resolve()
    assert not Path(swap.new).exists()


def test_rollback_last_resyncs_the_venv_an_update_moved(apply_repo: Path) -> None:
    _link_live_venv(apply_repo)
    update_apply_contract.write_last_good(
        update_apply_contract.LastGoodRecord(
            merge_sha="fedcba9876543",
            rollback_to=_ROLLBACK,
            applied_at=1.0,
            driven_by="lead",
            snapshots=[],
            programs=[],
            apps=[],
            needs_system_services_restart=False,
        ),
        apply_repo,
    )
    runner = _rollback_runner(apply_repo)
    runner.respond(
        ("git", "diff", "--name-only"),
        _Result(stdout=_BACKEND_MANIFEST_DIFF.split("\t")[1]),
    )
    runner.respond(
        ("uv", "cache", "dir"), _Result(stdout=f"{_uv_cache_dir(apply_repo)}\n")
    )

    assert _rollback(runner, apply_repo) == 0

    syncs = [
        (argv, env)
        for argv, env in zip(runner.calls, runner.envs)
        if argv[:2] == ["uv", "sync"]
    ]
    # Through the link, into the venv the restored tree runs.
    assert syncs == [(["uv", "sync", "--all-packages", "--frozen"], None)]


def _venv_moving_rollback_point(repo_root: Path) -> _RecordingRunner:
    """A kept rollback point of an update that moved the venv, and the runner to roll it back with ``agent-a``
    stopped."""
    _link_live_venv(repo_root)
    update_apply_contract.write_last_good(
        update_apply_contract.LastGoodRecord(
            merge_sha="fedcba9876543",
            rollback_to=_ROLLBACK,
            applied_at=1.0,
            driven_by="lead",
            snapshots=[],
            programs=[],
            apps=[],
            needs_system_services_restart=False,
        ),
        repo_root,
    )
    runner = _rollback_runner(repo_root)
    runner.respond(
        ("git", "diff", "--name-only"),
        _Result(stdout=_BACKEND_MANIFEST_DIFF.split("\t")[1]),
    )
    runner.respond(
        ("uv", "cache", "dir"), _Result(stdout=f"{_uv_cache_dir(repo_root)}\n")
    )
    _lists_agent_a_stopped(runner)
    return runner


def test_rollback_last_upgrades_the_stopped_agents_once_it_has_re_synced_the_restored_venv(
    apply_repo: Path,
) -> None:
    runner = _venv_moving_rollback_point(apply_repo)

    assert _rollback(runner, apply_repo) == 0

    assert runner.argvs_starting("mngr", "upgrade") == [_UPGRADE_STOPPED_A]
    assert runner.calls.index(
        ["uv", "sync", "--all-packages", "--frozen"]
    ) < runner.calls.index(_UPGRADE_STOPPED_A)
    assert runner.cwds_of("mngr", "upgrade") == [str(apply_repo)]


def test_rollback_last_says_on_the_notice_that_it_is_upgrading_the_stopped_agents(
    apply_repo: Path,
) -> None:
    runner = _venv_moving_rollback_point(apply_repo)

    def caption() -> str | None:
        point = _rollback_point(apply_repo)
        assert point is not None
        return point.progress

    captions = _seen_at_upgrade(runner, caption)

    assert _rollback(runner, apply_repo) == 0

    assert captions == [update_apply._ROLLBACK_PROGRESS_UPGRADING_AGENTS]


@pytest.mark.parametrize(
    ("command", "outcome"),
    [
        (("mngr", "upgrade"), _Result(returncode=1, stderr="Traceback: boom\n")),
        (("mngr", "upgrade"), subprocess.TimeoutExpired(_UPGRADE_STOPPED_A, 60.0)),
        (("mngr", "upgrade"), FileNotFoundError("mngr: not found")),
        (("mngr", "list"), _Result(returncode=1, stderr="Traceback: boom\n")),
    ],
    ids=["upgrade-exit-1", "upgrade-timed-out", "upgrade-missing-mngr", "list-exit-1"],
)
def test_a_stopped_agent_upgrade_that_fails_leaves_the_rollback_as_it_was(
    apply_repo: Path, command: tuple[str, ...], outcome: object
) -> None:
    runner = _venv_moving_rollback_point(apply_repo)
    runner.respond(command, outcome)

    assert _rollback(runner, apply_repo) == 0

    settled = _rollback_point(apply_repo)
    assert settled is not None
    assert settled.outcome == "Rolled back to the previous version."
    assert not update_apply_contract.emergency_path(apply_repo).exists()


def test_rollback_last_whose_venv_re_sync_failed_upgrades_no_agent(
    apply_repo: Path,
) -> None:
    runner = _venv_moving_rollback_point(apply_repo)
    runner.respond(
        ("uv", "sync", "--all-packages", "--frozen"),
        _Result(returncode=1, stderr="error: Failed to fetch"),
    )

    assert _rollback(runner, apply_repo) == 3

    assert runner.ran("uv", "sync", "--all-packages", "--frozen")
    assert not runner.ran("mngr", "list")
    assert not runner.ran("mngr", "upgrade")


def test_rollback_last_of_an_update_that_left_the_venv_alone_upgrades_no_agent(
    apply_repo: Path,
) -> None:
    _write_openable_app(apply_repo, "chat")
    _write_registry(apply_repo, {"chat": _CHAT_ROW_URL})
    assert (
        _apply_keeping_the_rollback_point(
            _apply_runner(_CHAT_FRONTEND_DIFF, apply_repo), apply_repo
        )
        == 0
    )
    runner = _rollback_runner(apply_repo)
    _lists_agent_a_stopped(runner)

    assert _rollback(runner, apply_repo) == 0

    assert not runner.ran("mngr", "list")
    assert not runner.ran("mngr", "upgrade")


def test_a_rollback_or_confirm_started_during_a_kept_points_landing_upgrade_refuses(
    apply_repo: Path, capsys
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)
    rollback_runner = _rollback_runner(apply_repo)
    exit_codes = _seen_at_upgrade(
        runner,
        lambda: (
            _rollback(rollback_runner, apply_repo),
            update_apply.confirm_last(apply_repo),
        ),
    )

    assert _apply_keeping_the_rollback_point(runner, apply_repo) == 0

    assert exit_codes == [(1, 1)]
    assert not rollback_runner.ran("git", "revert")
    record = _rollback_point(apply_repo)
    assert record is not None and record.progress is None and record.outcome is None
    assert (
        "error: another rollback or confirm of this point is already running."
        in capsys.readouterr().err
    )


@pytest.mark.parametrize(
    ("is_point_kept", "is_upgraded"),
    [(True, False), (False, True)],
    ids=["point-kept", "no-point"],
)
def test_a_landing_upgrade_runs_beside_a_rollback_or_confirm_only_without_a_kept_point(
    apply_repo: Path, capsys, is_point_kept: bool, is_upgraded: bool
) -> None:
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)
    lock_path = update_apply_contract.rollback_lock_path(apply_repo)
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = (
            _apply_keeping_the_rollback_point(runner, apply_repo)
            if is_point_kept
            else _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)
        )

    assert code == 0
    assert runner.ran("mngr", "upgrade") is is_upgraded
    assert (
        "so the stopped agents were not upgraded" in capsys.readouterr().err
    ) is not is_upgraded


def _turn_the_agent_upgrade_off(repo_root: Path) -> None:
    config = repo_root / update_agent_upgrade.UPDATES_CONFIG_PATH
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("upgrade_agents = false\n")


def test_a_landed_apply_with_the_agent_upgrade_off_upgrades_no_agent(
    apply_repo: Path,
) -> None:
    _turn_the_agent_upgrade_off(apply_repo)
    runner = _apply_runner(_BACKEND_MANIFEST_DIFF, apply_repo)
    _lists_agent_a_stopped(runner)

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert not runner.ran("mngr", "list")
    assert not runner.ran("mngr", "upgrade")


def test_rollback_last_with_the_agent_upgrade_off_upgrades_no_agent(
    apply_repo: Path,
) -> None:
    _turn_the_agent_upgrade_off(apply_repo)
    runner = _venv_moving_rollback_point(apply_repo)

    assert _rollback(runner, apply_repo) == 0

    assert runner.ran("uv", "sync", "--all-packages", "--frozen")
    assert not runner.ran("mngr", "list")
    assert not runner.ran("mngr", "upgrade")


def test_the_preflight_boots_the_entry_points_supervisord_runs() -> None:
    commands: dict[str, str] = {}
    for conf in sorted(
        (_WORKSPACE_ROOT / update_layout.SUPERVISORD_DROPIN_DIR).glob("*.conf")
    ):
        parser = configparser.RawConfigParser()
        parser.read(conf)
        for section in parser.sections():
            if section.startswith("program:"):
                commands[section.removeprefix("program:")] = parser.get(
                    section, "command"
                )
    venv = Path("/venvs/fresh")
    spawner = _FakeSpawner()
    http = _FakeHttp(_all_healthy)

    update_probes.preflight(_WORKSPACE_ROOT, http, spawner, _no_sleep, venv=venv)
    update_probes.preflight_chat(_WORKSPACE_ROOT, http, spawner, _no_sleep, venv=venv)

    for program, spawned in (
        (update_probes.SHELL_PROGRAM, spawner.spawns[0]),
        ("chat", spawner.spawns[1]),
    ):
        script = Path(spawned[0])
        assert script.parent == venv / "bin"
        # supervisord execs that script by name, from .venv/bin first on its PATH.
        assert re.search(
            rf"(^|[\s/]){re.escape(script.name)}(\s|\"|$)", commands[program]
        ), (
            program,
            commands[program],
        )


def test_an_apply_that_changes_a_user_package_syncs_it_in_place_and_its_failure_stops_only_it(
    apply_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The fixture's root members name only its built-in apps, so these are user packages.
    for name in ("widget", "gadget", "gizmo"):
        _write_app(apply_repo, name, name, f"{name}-app", False)
    runner = _apply_runner(
        "M\tsystem/apps/widget/uv.lock\nM\tsystem/apps/gadget/pyproject.toml\n"
        "M\tsystem/apps/gizmo/uv.lock\n",
        apply_repo,
    )
    runner.respond(
        ("uv", "sync", "--locked", "--project", "system/apps/gadget"),
        _Result(returncode=1, stderr="error: the lockfile needs to be updated"),
    )
    # gizmo's venv cannot be linked: a file holds the path its target would take.
    gizmo_target = venv_links.target_for(
        update_environment._venvs_root(apply_repo, runner),
        apply_repo / "system/apps/gizmo",
    )
    gizmo_target.parent.mkdir(parents=True, exist_ok=True)
    gizmo_target.write_text("not a venv")

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert runner.ran("uv", "sync", "--locked", "--project", "system/apps/widget")
    assert runner.ran("uv", "sync", "--locked", "--project", "system/apps/gadget")
    assert not runner.ran("uv", "sync", "--locked", "--project", "system/apps/gizmo")
    assert (apply_repo / "system/apps/widget/.venv").is_symlink()
    err = capsys.readouterr().err
    assert "uv sync --locked --project system/apps/gadget failed" in err
    assert "the lockfile needs to be updated" in err
    assert "warning: system/apps/gizmo:" in err


def test_a_user_package_sync_with_no_uv_cache_to_link_into_stops_only_that_package(
    apply_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_app(apply_repo, "widget", "widget", "widget-app", False)
    runner = _apply_runner("M\tsystem/apps/widget/uv.lock\n", apply_repo)
    runner.respond(("uv", "cache", "dir"), _Result(returncode=2, stderr="no cache"))

    assert _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo) == 0

    assert not runner.ran("uv", "sync", "--locked", "--project", "system/apps/widget")
    assert (
        "warning: system/apps/widget: `uv cache dir` failed" in capsys.readouterr().err
    )


# apply: the registry row of a program the merged tree no longer declares


def test_read_supervisord_programs_lists_programs_and_listeners_across_the_drop_ins(
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / update_layout.SUPERVISORD_DROPIN_DIR).mkdir(parents=True)
    (repo_root / update_layout.SUPERVISORD_CONF).write_text(
        "[supervisord]\nnodaemon=true\n[program:cron]\ncommand=cron\n"
    )
    (repo_root / update_layout.SUPERVISORD_DROPIN_DIR / "screen.conf").write_text(
        "[program:screen]\ncommand=screen-service\n\n[group:screen-stack]\nprograms=screen-xorg\n"
    )
    (repo_root / update_layout.SUPERVISORD_DROPIN_DIR / "screen-watch.conf").write_text(
        "[eventlistener:screen-watch]\ncommand=screen-watch\n"
    )

    assert update_probes.read_supervisord_programs(repo_root) == frozenset(
        {"cron", "screen", "screen-watch"}
    )
    assert update_probes.read_supervisord_programs(tmp_path / "no-such-repo") is None


def test_the_apply_prunes_registry_rows_whose_program_the_merged_tree_no_longer_declares(
    apply_repo: Path,
) -> None:
    # Nothing but a program's own start ever rewrote its row, and the removed browser
    # app's program never starts again: without the prune the launcher keeps a dead
    # "Browser" tile and the share gateway a dead origin for the life of the workspace.
    (apply_repo / update_layout.SUPERVISORD_DROPIN_DIR).mkdir(parents=True)
    (apply_repo / update_layout.SUPERVISORD_CONF).write_text(
        "[supervisord]\nnodaemon=true\n"
    )
    (apply_repo / update_layout.SUPERVISORD_DROPIN_DIR / "screen.conf").write_text(
        "[program:screen]\ncommand=screen-service\n"
    )
    registry = apply_repo / update_layout.APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        '[[apps]]\nname = "screen"\nurl = "http://localhost:8090"\nprogram = "screen"\n\n'
        '[[apps]]\nname = "browser"\nurl = "http://localhost:8081"\nprogram = "browser"\n\n'
        '[[apps]]\nname = "files-preview"\nurl = "http://localhost:8650"\n'
    )
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    removals = [
        argv
        for argv in runner.calls
        if argv[1:4] == [update_layout.FORWARD_PORT_SCRIPT, "--remove", "--name"]
    ]
    assert [argv[4] for argv in removals] == ["browser"]
    prune_index = runner.calls.index(removals[0])
    restart_index = runner.calls.index(
        ["mngr", "start", "--restart", "system-services"]
    )
    assert prune_index < restart_index


def test_the_apply_prunes_no_registry_row_when_the_tree_has_no_supervisord_table(
    apply_repo: Path,
) -> None:
    registry = apply_repo / update_layout.APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        '[[apps]]\nname = "browser"\nurl = "http://localhost:8081"\nprogram = "browser"\n'
    )
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not [
        argv
        for argv in runner.calls
        if argv[1:3] == [update_layout.FORWARD_PORT_SCRIPT, "--remove"]
    ]


def test_the_apply_reports_a_registry_it_cannot_parse_and_prunes_nothing(
    apply_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (apply_repo / update_layout.SUPERVISORD_DROPIN_DIR).mkdir(parents=True)
    (apply_repo / update_layout.SUPERVISORD_CONF).write_text(
        "[supervisord]\nnodaemon=true\n"
    )
    registry = apply_repo / update_layout.APPS_REGISTRY_PATH
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text("[[apps]\nname = ")
    runner = _apply_runner(_DOCS_DIFF, apply_repo)

    code = _apply(runner, _FakeHttp(_all_healthy), _FakeSpawner(), apply_repo)

    assert code == 0
    assert not [
        argv
        for argv in runner.calls
        if argv[1:3] == [update_layout.FORWARD_PORT_SCRIPT, "--remove"]
    ]
    assert (
        f"warning: could not read the app registry {update_layout.APPS_REGISTRY_PATH}"
        in capsys.readouterr().err
    )


def test_recover_runs_from_the_command_line(apply_repo: Path) -> None:
    # Boot and cron reach the rollback through the command, not the function, so the
    # command's argument list has to match the function's; with no marker, the
    # unattended guard answers silently.
    assert (
        update_self.main(
            ["recover", "--if-stale", "--no-restart", "--repo-root", str(apply_repo)]
        )
        == 0
    )


def test_a_workspace_with_no_update_settings_takes_the_release_its_desktop_app_supports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A desktop app from before the update settings writes none, so a workspace it alone drives asks it."""
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo,
        merged_tags=("minds-v0.3.5",),
        unmerged_tags=("minds-v0.3.9", "minds-v0.4.0"),
    )
    _install_fake_latchkey(
        monkeypatch,
        tmp_path / "desktop-bin",
        body=json.dumps({"workspace_template_ref": "minds-v0.3.9"}),
        status="200",
    )

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 0
    )

    resolved = json.loads(capsys.readouterr().out)
    assert resolved["ref"] == "minds-v0.3.9"


def test_a_workspace_with_no_update_settings_and_no_desktop_app_says_it_follows_no_channel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo, merged_tags=("minds-v0.3.5",), unmerged_tags=("minds-v0.3.9",)
    )

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 1
    )

    assert "holds no update settings" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("status", "exit_code", "body", "why"),
    [
        ("404", 0, "", "too old to report its version"),
        ("403", 0, "", "too old to report its version"),
        ("500", 0, "", "returned HTTP 500"),
        ("200", 0, "<html>", "could not be parsed"),
        (
            "200",
            0,
            '{"workspace_template_ref": ""}',
            "reported an empty workspace_template_ref",
        ),
        ("000", 7, "", "could not reach the Imbue Studio app"),
    ],
    ids=[
        "an-app-from-before-the-version-route",
        "a-gateway-that-denies-the-route",
        "an-app-that-fails",
        "an-answer-that-is-not-json",
        "an-app-that-names-no-release",
        "no-app-running",
    ],
)
def test_a_workspace_with_no_update_settings_says_why_its_desktop_app_named_no_release(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    status: str,
    exit_code: int,
    body: str,
    why: str,
) -> None:
    """Opening the workspace in such an app writes no settings, so what the app answered is what the user can
    act on."""
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo, merged_tags=("minds-v0.3.5",), unmerged_tags=("minds-v0.3.9",)
    )
    _install_fake_latchkey(
        monkeypatch,
        tmp_path / "desktop-bin",
        body=body,
        status=status,
        exit_code=exit_code,
    )

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 1
    )

    captured = capsys.readouterr()
    assert "holds no update settings" in captured.err
    assert why in captured.err
    assert "Traceback" not in captured.err


def test_a_workspace_that_follows_a_channel_never_asks_a_desktop_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The channel's version is the newest the workspace may take, whatever a desktop app supports."""
    repo = tmp_path / "repo"
    _init_workspace_repo(
        repo,
        merged_tags=("minds-v0.3.5",),
        unmerged_tags=("minds-v0.3.9", "minds-v0.4.0"),
    )
    _stage_channel_version(repo, "", error="the feed is down")
    _install_fake_latchkey(
        monkeypatch,
        tmp_path / "desktop-bin",
        body=json.dumps({"workspace_template_ref": "minds-v0.4.0"}),
        status="200",
    )

    assert (
        update_self.main(["resolve-target", "--local-tags", "--repo-root", str(repo)])
        == 1
    )

    assert "the feed is down" in capsys.readouterr().err
