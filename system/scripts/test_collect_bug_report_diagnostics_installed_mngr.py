"""The collector's chat transcripts, fetched through the real installed ``mngr``.

The unit tests stub mngr, so they can say neither whether the target the collector hands
it is one mngr resolves, nor what mngr makes of a real stream. Inside a workspace
container the host record in the host dir is stamped by the outer provider that built it,
so ``mngr list`` names the host after that record (``workspace-1``) rather than
``localhost``, and a target composed from the listing is only as good as the installed
mngr's willingness to resolve it.

So this drives the collector's ``list_agents`` -> ``fetch_transcripts`` path against the
installed binary over a host dir shaped like a workspace's: a record naming the host
something other than ``localhost``, and one agent with a real ATIF stream. A change to
mngr's addressing, or to what it makes of the records a harness writes, shows up here
rather than as archives with no ``chats/`` member or with every line's speaker rewritten.
The same listing's work dir is how the collector finds a worker's task logs, so that
column is checked against the installed mngr too.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from imbue.mngr.agents.common_transcript_records import (
    PINNED_ATIF_SCHEMA_VERSION,
    HeaderRecord,
    StepRecord,
    StepSource,
)
from imbue.mngr.hosts.common import get_agent_state_dir_path
from imbue.mngr.interfaces.data_types import CertifiedHostData
from imbue.mngr.primitives import AgentId, HostId
from workspace_bare_scripts.collect_bug_report_diagnostics import Collector

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _atif_stream_records(
    timestamp: datetime = datetime(2026, 9, 14, 12, tzinfo=timezone.utc),
) -> list[dict[str, object]]:
    """A stream as a harness writes one: the header, then who said what.

    Built through mngr's own record models, so a change to the shape the
    emitters must write reaches this fixture rather than leaving it asserting
    against a shape nothing produces any more. The header carries no timestamp,
    and a step's ``source`` is the speaker -- the two properties the collector's
    reader has to survive and preserve.
    """
    header = HeaderRecord.model_validate(
        {
            "type": "header",
            "event_id": "header-" + "0" * 32,
            "emitter": "claude/common_transcript",
            "schema_version": PINNED_ATIF_SCHEMA_VERSION,
        }
    )
    asked = StepRecord(
        type="step",
        event_id="u1-user",
        emitter="claude/common_transcript",
        timestamp=_iso(timestamp),
        source=StepSource.USER,
        message="what did the update change",
    )
    answered = StepRecord(
        type="step",
        event_id="a1-agent",
        emitter="claude/common_transcript",
        timestamp=_iso(timestamp + timedelta(seconds=1)),
        source=StepSource.AGENT,
        message="the launch path",
    )
    return [
        record.model_dump(mode="json", exclude_none=True)
        for record in (header, asked, answered)
    ]


def _agent_with_events_dir(
    host_dir: Path, agent_name: str, events_source: str, work_dir: str = "/tmp/test"
) -> Path:
    """A minimal agent record under ``host_dir``; returns its ``events/<source>`` dir."""
    agent_id = AgentId.generate()
    agent_dir = get_agent_state_dir_path(host_dir, agent_id)
    agent_dir.mkdir(parents=True)
    (agent_dir / "data.json").write_text(
        json.dumps(
            {
                "id": str(agent_id),
                "name": agent_name,
                "type": "claude",
                "command": "sleep 1",
                "work_dir": work_dir,
                "create_time": "2026-01-01T00:00:00+00:00",
            }
        )
    )
    events_dir = agent_dir / "events" / events_source
    events_dir.mkdir(parents=True)
    return events_dir


def _workspace_shaped_host_dir(tmp_path: Path) -> Path:
    """A host dir as the outer provider leaves it: its id, and a record naming the host.

    The record is written through mngr's own model, the same shape ``set_certified_data``
    persists, with the name the user gave the workspace rather than ``localhost``.
    """
    host_dir = tmp_path / "host"
    host_dir.mkdir()
    host_id = HostId.generate()
    (host_dir / "host_id").write_text(str(host_id))
    now = datetime.now(timezone.utc)
    record = CertifiedHostData(
        host_id=str(host_id), host_name="workspace-1", created_at=now, updated_at=now
    )
    (host_dir / "data.json").write_text(
        json.dumps(record.model_dump(by_alias=True, mode="json"), indent=2)
    )
    return host_dir


def _use_installed_mngr(
    host_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> str:
    """This checkout's pinned mngr, pointed at ``host_dir``; its path, for the collector to run."""
    mngr_binary = shutil.which("mngr")
    # The checkout's .venv is a link to a target beside the uv cache, so compare the venvs.
    assert (
        mngr_binary is not None
        and Path(mngr_binary).parent.resolve()
        == (_REPO_ROOT / ".venv" / "bin").resolve()
    ), f"the mngr on PATH is not this checkout's pinned install: {mngr_binary}"
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))
    # A temp cwd, so mngr does not read this checkout's own .mngr/settings.toml as project settings.
    monkeypatch.chdir(tmp_path)
    return mngr_binary


@pytest.mark.timeout(120)
def test_transcripts_are_fetched_through_the_installed_mngr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host_dir = _workspace_shaped_host_dir(tmp_path)
    events_dir = _agent_with_events_dir(host_dir, "chatty", "claude/common_transcript")
    (events_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(record) for record in _atif_stream_records()) + "\n"
    )
    mngr_binary = _use_installed_mngr(host_dir, tmp_path, monkeypatch)
    collector = Collector(mngr_binary=mngr_binary)

    members = collector.collect_transcript_members(60.0)

    assert [name for name, _content, _written_at in members] == [
        "chats/chatty-claude.jsonl"
    ]
    collected = [
        json.loads(line) for line in members[0][1].splitlines() if line.strip()
    ]
    assert [
        record.get("message") for record in collected if record["type"] == "step"
    ] == [
        "what did the update change",
        "the launch path",
    ]
    # Who spoke each line survives collection: it is the field an event-stream
    # read replaces with the path the stream was read from.
    assert [record["source"] for record in collected if record["type"] == "step"] == [
        "user",
        "agent",
    ]


class _FetchRecordingCollector(Collector):
    """The collector, recording which agents it asked the installed mngr for a transcript of."""

    def __init__(self, *, mngr_binary: str) -> None:
        super().__init__(mngr_binary=mngr_binary)
        self.fetched_agent_ids: set[str] = set()

    def fetch_transcripts(
        self, targets: Sequence[str], timeout: float
    ) -> dict[str, str]:
        self.fetched_agent_ids.update(target.split("@", 1)[0] for target in targets)
        return super().fetch_transcripts(targets, timeout)


@pytest.mark.timeout(180)
def test_only_the_chats_a_report_keeps_are_fetched_through_the_installed_mngr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The collector picks which chats to ask mngr for by the agent activity time
    the installed mngr lists for each, then asks it for exactly those. An mngr
    that stopped listing the time would fetch every chat, and one that read it
    from somewhere other than the agent's activity record would keep the wrong
    ones."""
    host_dir = _workspace_shaped_host_dir(tmp_path)
    now = datetime.now(timezone.utc)
    ids_by_name: dict[str, str] = {}
    for index in range(7):
        name = "fresh" if index == 0 else f"stale-{index}"
        written = now - timedelta(minutes=1 if index == 0 else 300 + 10 * index)
        events_dir = _agent_with_events_dir(host_dir, name, "claude/common_transcript")
        (events_dir / "events.jsonl").write_text(
            "\n".join(json.dumps(record) for record in _atif_stream_records(written))
            + "\n"
        )
        agent_dir = events_dir.parents[2]
        activity = agent_dir / "activity" / "agent"
        activity.parent.mkdir()
        activity.write_text("{}")
        os.utime(activity, (written.timestamp(), written.timestamp()))
        ids_by_name[name] = agent_dir.name
    mngr_binary = _use_installed_mngr(host_dir, tmp_path, monkeypatch)
    collector = _FetchRecordingCollector(mngr_binary=mngr_binary)

    started = time.monotonic()
    members = collector.collect_transcript_members(60.0)

    kept = ["fresh", "stale-1", "stale-2", "stale-3", "stale-4"]
    assert [name for name, _content, _written_at in members] == [
        f"chats/{name}-claude.jsonl" for name in kept
    ], f"collected in {time.monotonic() - started:.1f}s"
    assert all("what did the update change" in content for _, content, _ in members)
    assert collector.fetched_agent_ids == {ids_by_name[name] for name in kept}


@pytest.mark.timeout(120)
def test_a_workers_task_logs_are_found_through_the_work_dir_the_installed_mngr_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker's worktree is wherever mngr put it, so the collector learns it from
    the listing; an mngr that stopped rendering ``{work_dir}`` in a list template
    would leave every worker's test-gate logs out of the report."""
    host_dir = _workspace_shaped_host_dir(tmp_path)
    worktree = tmp_path / "worktrees" / "update-self-0123"
    gate_log = worktree / "data" / ".tasks" / "update-self" / "gate5" / "chat.log"
    gate_log.parent.mkdir(parents=True)
    gate_log.write_text("6 failed, 4560 passed\n")
    _agent_with_events_dir(
        host_dir, "update-self", "claude/common_transcript", work_dir=str(worktree)
    )
    mngr_binary = _use_installed_mngr(host_dir, tmp_path, monkeypatch)
    collector = Collector(
        mngr_binary=mngr_binary, workspace_dir=str(tmp_path / "workspace")
    )

    members, dropped = collector.collect_task_log_members(60.0)

    assert [(name, content) for name, content, _written_at in members] == [
        ("task-logs/update-self/update-self/gate5/chat.log", "6 failed, 4560 passed")
    ]
    assert dropped == 0
