"""Which commits count as changes, and where a commit with no note is listed (the Changes spec, section 5).

A commit counts when one of this workspace's agents made it: its author is ``<agent id>@<host id>`` for one of this
workspace's host ids. The current host id is in the host's ``data.json``; a restore onto a new machine can re-stamp
it, so every host id that appears on a commit with a note counts too (only this workspace's agents write notes on
its notes ref). Merge commits never count. A commit with a note always counts; one without counts only when it
changed something the user owns (an app, a skill, Studio) and is newer than the cutoff, the oldest commit with a
note. Linking an app to its own repository joins a split of the app's history into the branch: those copies carry
the original authors, and are left out.
"""

import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from user_changes.apps import AppCatalog
from user_changes.git import run_git
from user_changes.notes import ChangeNote, read_all_notes

HOST_DIR_ENV_VAR: Final[str] = "MNGR_HOST_DIR"
DEFAULT_HOST_DIR: Final[str] = "/home/user/.mngr"
LINK_MARKER_PATTERN: Final[str] = "^app-install: link "
AGENT_EMAIL: Final[re.Pattern[str]] = re.compile(
    r"^(?P<agent>agent-[0-9A-Za-z]+)@(?P<host>host-[0-9A-Za-z]+)$"
)
_RECORD: Final[str] = "\x1e"
_FIELD: Final[str] = "\x1f"


class CommitFacts(FrozenModel):
    """What the history says about one commit an agent of this workspace made."""

    commit: str = Field(description="The full commit id")
    author_email: str = Field(description="The commit's author email")
    authored_at: int = Field(description="The author time, seconds since the epoch")
    subject: str = Field(description="The first line of the commit message")
    paths: tuple[str, ...] = Field(description="The files it changed")


class ListedCommit(FrozenModel):
    """A commit Changes lists: its facts, its note if any, and the apps its files belong to."""

    facts: CommitFacts = Field(description="The commit")
    note: ChangeNote | None = Field(
        description="Its note; None for a commit with no readable note"
    )
    path_app_ids: tuple[str, ...] = Field(
        description="The apps or skills its files belong to, else studio"
    )


def current_host_id(environ: Mapping[str, str] | None = None) -> str | None:
    """This machine's host id, from the host's ``data.json``; None when it cannot be read."""
    source = os.environ if environ is None else environ
    path = Path(source.get(HOST_DIR_ENV_VAR) or DEFAULT_HOST_DIR) / "data.json"
    try:
        host_id = json.loads(path.read_text(encoding="utf-8")).get("host_id")
    except (OSError, json.JSONDecodeError, AttributeError):
        return None
    return str(host_id) if host_id else None


def host_of(email: str) -> str | None:
    match = AGENT_EMAIL.match(email)
    return match.group("host") if match else None


def agent_of(email: str) -> str | None:
    match = AGENT_EMAIL.match(email)
    return match.group("agent") if match else None


def _authors_of(repo: Path, commits: Iterable[str]) -> dict[str, str]:
    """The author email of each commit that exists in the repository."""
    wanted = list(commits)
    if not wanted:
        return {}
    output = run_git(
        repo,
        ["log", "--no-walk=unsorted", "--ignore-missing", "--stdin", "--format=%H %ae"],
        "\n".join(wanted) + "\n",
    )
    return dict(line.split(" ", 1) for line in output.splitlines() if " " in line)


def workspace_host_ids(
    repo: Path, notes: Mapping[str, ChangeNote | None], host_id: str | None
) -> frozenset[str]:
    """This machine's host id, and every host id on a commit with a note."""
    hosts = {host_id} if host_id else set()
    for email in _authors_of(repo, notes).values():
        host = host_of(email)
        if host:
            hosts.add(host)
    return frozenset(hosts)


def link_split_heads(repo: Path, branch: str) -> tuple[str, ...]:
    """The split of an app's history each link marker on the branch joins (its second parent)."""
    output = run_git(
        repo,
        [
            "log",
            branch,
            "--merges",
            "-E",
            f"--grep={LINK_MARKER_PATTERN}",
            "--format=%P",
        ],
    )
    return tuple(
        parents.split()[1]
        for parents in output.splitlines()
        if len(parents.split()) > 1
    )


def agent_commits(
    repo: Path, branch: str, hosts: frozenset[str], extra_args: Iterable[str] = ()
) -> list[CommitFacts]:
    """Every non-merge commit on the branch an agent on one of ``hosts`` made, newest first."""
    if not hosts:
        return []
    author_pattern = "@(" + "|".join(re.escape(host) for host in sorted(hosts)) + ")>"
    excluded = [f"^{head}" for head in link_split_heads(repo, branch)]
    output = run_git(
        repo,
        [
            "log",
            branch,
            *excluded,
            *extra_args,
            "--no-merges",
            "-E",
            f"--author={author_pattern}",
            f"--format={_RECORD}%H{_FIELD}%ae{_FIELD}%at{_FIELD}%s",
            "--name-only",
        ],
    )
    return _parse_log(output)


def _parse_log(output: str) -> list[CommitFacts]:
    commits: list[CommitFacts] = []
    for record in output.split(_RECORD)[1:]:
        header, _sep, names = record.partition("\n")
        commit, email, authored_at, subject = header.split(_FIELD, 3)
        commits.append(
            CommitFacts(
                commit=commit,
                author_email=email,
                authored_at=int(authored_at),
                subject=subject,
                paths=tuple(name for name in names.splitlines() if name.strip()),
            )
        )
    return commits


def facts_of(repo: Path, commits: Iterable[str]) -> list[CommitFacts]:
    """The facts of the given commits, in the order given."""
    wanted = list(commits)
    if not wanted:
        return []
    output = run_git(
        repo,
        [
            "log",
            "--no-walk=unsorted",
            "--stdin",
            f"--format={_RECORD}%H{_FIELD}%ae{_FIELD}%at{_FIELD}%s",
            "--name-only",
        ],
        "\n".join(wanted) + "\n",
    )
    return _parse_log(output)


def path_app_ids(catalog: AppCatalog, paths: Iterable[str]) -> tuple[str, ...]:
    """The apps or skills whose files a commit changed, in first-seen order."""
    found: list[str] = []
    for path in paths:
        for app_id in catalog.app_ids_for_path(path):
            if app_id not in found:
                found.append(app_id)
    return tuple(found)


def is_qualifying(catalog: AppCatalog, facts: CommitFacts) -> bool:
    """Whether a commit changed something the user owns, so it needs a note."""
    return bool(path_app_ids(catalog, facts.paths))


def listed_commits(
    repo: Path, branch: str, notes_ref: str, catalog: AppCatalog, host_id: str | None
) -> list[ListedCommit]:
    """Every commit Changes lists on the branch, newest first."""
    notes = read_all_notes(repo, notes_ref)
    hosts = workspace_host_ids(repo, notes, host_id)
    commits = agent_commits(repo, branch, hosts)
    noted_times = [facts.authored_at for facts in commits if facts.commit in notes]
    if not noted_times:
        return []
    cutoff = min(noted_times)
    listed: list[ListedCommit] = []
    for facts in commits:
        is_noted = facts.commit in notes
        apps = path_app_ids(catalog, facts.paths)
        if not is_noted and (not apps or facts.authored_at < cutoff):
            continue
        listed.append(
            ListedCommit(facts=facts, note=notes.get(facts.commit), path_app_ids=apps)
        )
    return listed


def turn_commits(repo: Path, agent_id: str, since: str) -> list[str]:
    """The commits that reached HEAD recently through this agent: its own, and the ones its merges brought in."""
    output = run_git(repo, ["log", "HEAD", f"--since={since}", "--format=%H %ae %P"])
    found: list[str] = []
    for line in output.splitlines():
        commit, email, *parents = line.split()
        if agent_of(email) != agent_id:
            continue
        if len(parents) > 1:
            brought = run_git(
                repo, ["rev-list", "--no-merges", f"{parents[0]}..{parents[1]}"]
            ).split()
            found.extend(brought)
        else:
            found.append(commit)
    return list(dict.fromkeys(found))


def commits_missing_notes(
    repo: Path,
    notes_ref: str,
    catalog: AppCatalog,
    agent_id: str,
    host_id: str | None,
    since: str,
) -> list[CommitFacts]:
    """The commits that reached HEAD recently through this agent, need a note (section 5), and have none."""
    candidates = turn_commits(repo, agent_id, since)
    if not candidates:
        return []
    notes = read_all_notes(repo, notes_ref)
    hosts = workspace_host_ids(repo, notes, host_id)
    missing: list[CommitFacts] = []
    for facts in facts_of(repo, candidates):
        if host_of(facts.author_email) not in hosts:
            continue
        if facts.commit not in notes and is_qualifying(catalog, facts):
            missing.append(facts)
    return missing
