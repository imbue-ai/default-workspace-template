from __future__ import annotations

import json
from pathlib import Path

import pytest

from migrate_workspace_skill import migrate_workspace

_WORKSPACE_ID = "agent-0000000000000000000000000000aaaa"
_RECREATED_CHAT = "agent-1111111111111111111111111111bbbb"
_DELETED_CHAT = "agent-2222222222222222222222222222cccc"
_NEW_CHAT = "agent-3333333333333333333333333333dddd"


def _write(root: Path, relative: str, content: str | bytes) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content)


def test_the_scan_lists_each_text_file_naming_an_old_id_beside_what_it_maps_to(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    checkout = tmp_path / "workspace"
    checkpoints = "data/.tasks/migrate-workspace"
    _write(
        checkout,
        f"{checkpoints}/agents.json",
        json.dumps(
            {"agents": [{"agent_id": _RECREATED_CHAT}, {"agent_id": _DELETED_CHAT}]}
        ),
    )
    _write(
        checkout,
        f"{checkpoints}/recreated-agents.jsonl",
        json.dumps({"source_agent_id": _RECREATED_CHAT, "created_agent_id": _NEW_CHAT})
        + "\n",
    )
    _write(
        checkout,
        "data/.state/system_interface/window_paths/desktop.json",
        json.dumps(
            {
                "windows": {
                    "a": {"path": f"/?chat={_RECREATED_CHAT}"},
                    "b": {"path": f"/?chat={_RECREATED_CHAT}"},
                }
            }
        ),
    )
    _write(
        checkout,
        "data/.tickets/wor-1.md",
        f"Ran on {_WORKSPACE_ID}, in {_DELETED_CHAT}\n",
    )
    _write(
        checkout,
        "data/.apps/files/cache.bin",
        b"\x00\x01" + _RECREATED_CHAT.encode() + b"\x00",
    )
    _write(checkout, "data/documents/notes.md", "Nothing about any chat\n")

    assert (
        migrate_workspace.main(
            [
                "scan-old-ids",
                "--source-workspace-id",
                _WORKSPACE_ID,
                "--local-repo-root",
                str(checkout),
            ]
        )
        == 0
    )

    result = json.loads(capfd.readouterr().out)
    assert result["old_ids"] == {
        _RECREATED_CHAT: _NEW_CHAT,
        _DELETED_CHAT: None,
        _WORKSPACE_ID: None,
    }
    # A binary file and the migration's own records are not listed.
    assert result["files"] == [
        {
            "path": "data/.state/system_interface/window_paths/desktop.json",
            "counts": {_RECREATED_CHAT: 2},
        },
        {
            "path": "data/.tickets/wor-1.md",
            "counts": {_DELETED_CHAT: 1, _WORKSPACE_ID: 1},
        },
    ]
